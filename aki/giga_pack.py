"""Install the official Sherpa-ONNX GigaAM archive, retaining only known data."""

import hashlib
import shutil
import tarfile
import tempfile
from pathlib import Path

from .asr_manifest import FILES, GIGA_PACKAGE
from .models import CAT, GIGA, _lock, _publish, digest, download, local_directory, valid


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
                download(
                    model.url,
                    path,
                    model.size,
                    model.sha,
                    lambda n, s: progress(n * 75 // 100, s),
                )
        if not path.is_file() or path.stat().st_size != model.size:
            raise ValueError("Нужен полный архив GigaAM v4 в формате tar.bz2.")
        if offline and dest.resolve() in path.resolve().parents:
            raise ValueError("Переместите архив за пределы папки установленной модели.")

        files = FILES[model.file]
        unpacked = sum(size for size, _ in files.values())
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
                if not valid(tmp, GIGA, full=True):
                    raise ValueError("Ошибка целостности распакованной модели GigaAM.")
                progress(model.size, model.size)
                _publish(stage, dest)
        if not offline:
            path.unlink()
        return dest
