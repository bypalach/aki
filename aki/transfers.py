"""Resumable model transport. Trust only the catalog sizes and SHA-256 values."""

import hashlib
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import requests


class TransferError(ValueError):
    """A failure on one source. Disk errors and user cancellation must propagate."""


class RangeRejected(TransferError):
    """A source cannot continue this partial file."""


def _notice(progress, text):
    callback = getattr(progress, "notice", None)
    if callback:
        callback(text)


def _read(response, partial, start, size, progress):
    if start and response.status_code == 416:
        raise RangeRejected("Источник не поддержал продолжение загрузки.")
    response.raise_for_status()
    if urlsplit(getattr(response, "url", "") or "").scheme == "http":
        raise TransferError("Источник перенаправил запрос на незащищённый адрес.")
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise TransferError("Сервер изменил формат файла.")
    if response.status_code == 206:
        match = re.fullmatch(
            r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", "")
        )
        if not match or tuple(map(int, match.groups())) != (start, size - 1, size):
            raise RangeRejected("Сервер прислал неверный диапазон данных.")
    elif response.status_code == 200:
        # The server ignored Range. Never append a second full copy.
        start = 0
    else:
        raise TransferError("Неожиданный ответ сервера.")
    length = response.headers.get("Content-Length")
    if length is not None and length != str(size - start):
        raise TransferError("Размер ответа сервера отличается от каталога.")
    if shutil.disk_usage(partial.parent).free < size - start:
        raise ValueError("Недостаточно места на диске моделей.")
    with partial.open("ab" if start else "wb") as output:
        for block in response.iter_content(256 * 1024):
            start += len(block)
            if start > size:
                raise TransferError("Сервер прислал лишние данные.")
            output.write(block)
            progress(start, size)
    if start != size:
        raise TransferError("Загрузка прервалась. Сохранена доступная часть файла.")


def download(url, path, size, sha, progress=lambda *_: None):
    """One attempt. A .part file is reusable across byte-identical mirrors."""
    path = Path(path)
    part = path.with_suffix(path.suffix + ".part")
    if part.is_symlink() or (
        part.exists() and (not part.is_file() or part.stat().st_nlink != 1)
    ):
        raise ValueError("Не удалось проверить временный файл загрузки.")
    offset = part.stat().st_size if part.exists() else 0
    if offset > size:
        part.unlink()
        offset = 0
    if shutil.disk_usage(path.parent).free < size - offset:
        raise ValueError("Недостаточно места на диске моделей.")
    if offset < size:
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            with requests.get(url, stream=True, headers=headers, timeout=(6, 32)) as r:
                _read(r, part, offset, size, progress)
        except requests.exceptions.SSLError:
            raise TransferError(
                "Ошибка проверки HTTPS. Проверьте дату и сертификаты."
            ) from None
        except requests.HTTPError as exc:
            code = getattr(exc.response, "status_code", 0)
            raise TransferError(f"Источник вернул HTTP {code}.") from None
        except requests.RequestException:
            # No URLs, proxy credentials, signed query strings or Python tracebacks in the UI.
            raise TransferError(
                "Соединение с сервером прервалось или истекло время ожидания."
            ) from None
    _notice(progress, "Проверка SHA-256")
    with part.open("rb") as f:
        value = hashlib.file_digest(f, "sha256").hexdigest()
    if value != sha:
        part.unlink()
        raise TransferError("SHA-256 не совпадает. Повреждённая копия удалена.")
    part.replace(path)


def fetch(urls, path, size, sha, progress):
    """Switch once per mirror, then retry the first. Do not loop on local errors."""
    attempts = [*urls, urls[0]]
    for index, url in enumerate(attempts):
        name = urlsplit(url).hostname
        label = (
            "Загрузка"
            if not index
            else "Повтор"
            if index == len(urls)
            else "Резервный источник"
        )
        _notice(progress, f"{label} · {name}")
        try:
            try:
                download(url, path, size, sha, progress)
            except RangeRejected:
                part = path.with_suffix(path.suffix + ".part")
                if not part.is_file() or not part.stat().st_size:
                    raise
                # Do not replay the same rejected Range on every mirror.
                # Only discard our own .part, never the installed file.
                part.unlink()
                _notice(progress, "Сервер отклонил докачку. Загружаю заново")
                download(url, path, size, sha, progress)
            return
        except TransferError as exc:
            if index == len(urls):
                raise TransferError(
                    f"{exc} Повторите загрузку или выберите файл с диска."
                ) from None
