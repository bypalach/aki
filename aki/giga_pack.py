"""Install the official Sherpa-ONNX GigaAM archive, retaining only known data."""

import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path

from .sources import GIGA_REV
from .transfers import TransferError, _notice, fetch
from .asr_manifest import FILES, GIGA_PACKAGE
from .models import CAT, GIGA, _lock, _publish, digest, download, local_directory, valid


def _components(root, dest, progress):
    """A second distribution of the exact same five graphs/data files.

    The extracted directory remains private until every member is verified.
    Completed members and .part files survive cancellation or a network outage.
    """
    cache = root / ".giga-download"
    stage = cache / dest.name
    for folder in (cache, stage):
        if folder.is_symlink() or folder.resolve().parent != folder.parent.resolve():
            raise ValueError("Проверьте временную папку GigaAM.")
        folder.mkdir(exist_ok=True)
    files = FILES[dest.name]
    total = sum(n for n, _ in files.values())
    finished = 0
    base = f"https://huggingface.co/csukuangfj/{GIGA_PACKAGE}/resolve/{GIGA_REV}/"
    for file, (size, sha) in files.items():
        path = stage / file
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Проверьте временные файлы GigaAM.")
        progress(finished, total)
        if not path.is_file() or path.stat().st_size != size or digest(path) != sha:
            _notice(progress, "Резервный источник · Hugging Face · " + file)
            fetch(
                (base + file,),
                path,
                size,
                sha,
                lambda n, _: progress(finished + n, total),
            )
        finished += size
    if not valid(cache, GIGA, full=True):
        raise ValueError("Проверка файлов GigaAM не пройдена.")
    progress(total, total)
    _publish(stage, dest)
    try:
        cache.rmdir()
    except OSError:
        pass
    return dest


def install_archive(root, source=None, progress=lambda *_: None):
    """Support network resume and offline import. Verify before parsing the tar."""
    model = CAT[GIGA]
    root = Path(root)
    dest = root / model.file
    offline = source is not None
    path = Path(source) if offline else root / (model.file + ".tar.bz2")
    if offline:
        local_directory(path.parent)
    start = 10 if offline else 80
    with _lock:
        root.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
            raise ValueError(
                "Проверьте папку GigaAM. Ссылки и обычные файлы не заменяются."
            )
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Укажите сам архив GigaAM без ссылок.")
        if not offline:
            if valid(root, GIGA, full=True):
                progress(model.size, model.size)
                return dest
            if not (
                path.exists()
                and path.stat().st_size == model.size
                and digest(path) == model.sha
            ):
                _notice(progress, "Загрузка · GitHub")
                try:
                    download(
                        model.url,
                        path,
                        model.size,
                        model.sha,
                        lambda n, s: progress(n * 75 // 100, s),
                    )
                except TransferError:
                    return _components(root, dest, progress)
        if not path.is_file() or path.stat().st_size != model.size:
            raise ValueError("Нужен полный архив GigaAM v4 в формате tar.bz2.")
        if offline and dest.resolve() in path.resolve().parents:
            raise ValueError("Переместите архив за пределы папки установленной модели.")

        files = FILES[model.file]
        unpacked = sum(size for size, _ in files.values())
        _notice(progress, "Проверка SHA-256 архива")
        with path.open("rb") as data:
            checksum = hashlib.sha256()
            while chunk := data.read(1024 * 1024):
                checksum.update(chunk)
                n = data.tell()
                progress(
                    n // 10 if offline else model.size * 75 // 100 + n // 20, model.size
                )
            if checksum.hexdigest() != model.sha:
                raise ValueError("SHA-256 архива GigaAM не совпадает.")
            if valid(root, GIGA, full=True):
                progress(model.size, model.size)
                return dest
            if shutil.disk_usage(root).free < unpacked:
                raise ValueError(
                    "Недостаточно места для распаковки GigaAM. Архив оставлен на диске."
                )
            _notice(progress, "Распаковка GigaAM v4")
            data.seek(0)
            with tempfile.TemporaryDirectory(dir=root, prefix="giga-import-") as tmp:
                stage = Path(tmp) / model.file
                stage.mkdir()
                wanted = {GIGA_PACKAGE + "/" + name: name for name in files}
                count = 0
                with tarfile.open(fileobj=data, mode="r:bz2") as archive:
                    for member in archive:
                        if member.name not in wanted:
                            continue
                        name = wanted[member.name]
                        if (
                            not member.isfile()
                            or member.size != files[name][0]
                            or (stage / name).exists()
                        ):
                            raise ValueError("Некорректный файл в архиве GigaAM.")
                        # No paths, permissions, links, executable scripts or
                        # test recordings are taken from archive metadata.
                        with (
                            archive.extractfile(member) as read,
                            (stage / name).open("xb") as out,
                        ):
                            while block := read.read(256 * 1024):
                                out.write(block)
                                count += len(block)
                                progress(
                                    (start * unpacked + count * (99 - start))
                                    * model.size
                                    // (100 * unpacked),
                                    model.size,
                                )
                _notice(progress, "Проверка распакованных файлов")
                if not valid(tmp, GIGA, full=True):
                    raise ValueError("Ошибка целостности распакованной модели GigaAM.")
                progress(model.size, model.size)
                _publish(stage, dest)
        if not offline:
            path.unlink()
        return dest
