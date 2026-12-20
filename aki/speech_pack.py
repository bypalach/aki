"""Local installation from a fixed manifest. Only the four pinned models are imported."""

from pathlib import Path
import hashlib
import shutil
import tempfile
import time
import zipfile

from .asr_manifest import FILES
from .models import CAT, SPEECH_PACK, _lock, valid, check_ru

NOTICES = (
    "README.md",
    "sources.txt",
    "licenses/Apache-2.0",
    "licenses/Silero-VAD-MIT.txt",
    "licenses/Silero-Models-CC-BY-NC-SA-4.0.txt",
)


def expected_members():
    """Use filenames and checksums from the application, never from the ZIP."""
    data = {}
    for key in SPEECH_PACK:
        m = CAT[key]
        if m.file in FILES:
            for name, entry in FILES[m.file].items():
                data[f"models/{m.file}/{name}"] = entry
        else:
            data[f"models/{m.file}"] = m.size, m.sha
    return data


def _stage(source, stage, progress):
    expected = expected_members()
    total = sum(v[0] for v in expected.values())
    if source.stat().st_size > total + 1024**2:
        raise ValueError("Архив превышает размер голосового набора.")
    if shutil.disk_usage(stage).free < total:
        raise ValueError("Недостаточно места для голосового набора.")
    with zipfile.ZipFile(source) as z:
        names = z.namelist()
        if any(name.startswith("models/vosk-model-spk-0.4/") for name in names):
            raise ValueError(
                "Это набор для старой версии AKI. Выберите AKI-voice-ru.zip с WeSpeaker."
            )
        if (
            len(set(names)) != len(names)
            or not set(expected).issubset(names)
            or set(names) - set(expected) - set(NOTICES)
        ):
            raise ValueError(
                "Нужен полный архив AKI-voice-ru.zip без посторонних файлов."
            )
        count = 0
        for name, (size, checksum) in expected.items():
            info = z.getinfo(name)
            if (
                info.file_size != size
                or info.flag_bits & 1
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or info.orig_filename != name
            ):
                raise ValueError("Некорректная запись в архиве речи.")
            p = stage / name
            p.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            remaining = size
            with z.open(info) as read, p.open("xb") as write:
                for chunk in iter(lambda: read.read(256 * 1024), b""):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("Превышен размер файла.")
                    digest.update(chunk)
                    write.write(chunk)
                    count += len(chunk)
                    progress(count, total)
            if remaining or digest.hexdigest() != checksum:
                raise ValueError("SHA-256 не совпадает. Установка отменена.")


def _commit(root, stage):
    """Keep working installations intact and roll back a failed replacement."""
    moves = []
    for key in SPEECH_PACK:
        dest = root / CAT[key].file
        if valid(root, key, full=True):
            continue
        if (
            dest.is_symlink()
            or dest.resolve().parent != root.resolve()
            or (dest.is_dir() and dest.name not in FILES)
        ):
            raise ValueError("Проверьте папку моделей. Ссылки не заменяются.")
        backup = (
            dest.with_name(f"{dest.name}.damaged-{time.time_ns()}")
            if dest.exists()
            else None
        )
        moves.append((stage / "models" / dest.name, dest, backup))
    committed = []
    try:
        for item in moves:
            new, dest, backup = item
            if backup:
                dest.rename(backup)
            committed.append(item)
            new.rename(dest)
    except OSError:
        for new, dest, backup in reversed(committed):
            if not new.exists():
                dest.rename(new)
            if backup:
                backup.rename(dest)
        raise


def install_pack(root, source, progress=lambda *_: None):
    """Stage and verify every byte before updating the live model directory."""
    root = Path(root)
    with _lock:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root, prefix="voice-install-") as tmp:
            try:
                _stage(Path(source), Path(tmp), progress)
            except (zipfile.BadZipFile, EOFError) as exc:
                raise ValueError("Архив речи повреждён. Скачайте его заново.") from exc
            _commit(root, Path(tmp))
        check_ru(root, progress)
