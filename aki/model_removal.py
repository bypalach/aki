"""Remove only the confirmed local copy of an item from AKI's pinned catalogue."""

import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from .asr_manifest import FILES
from .models import CAT, GIGA, _lock, local_directory

SPEECH_INPUT = frozenset(("Речь RU", "Диктор", "Диктор Vosk", "Silero VAD"))
MIC_MODELS = SPEECH_INPUT | {GIGA}
BUSY = "Модель используется. Завершите текущую задачу и повторите удаление."
CHANGED = "Содержимое модели изменилось. Проверьте файлы и подтвердите удаление заново."
UNSAFE = "В папке модели есть посторонние файлы или ссылки. Проверьте папку вручную."


@dataclass(frozen=True)
class LocalCopy:
    key: str
    path: Path
    size: int
    entries: tuple


def inspect_copy(root, key, builtin=None):
    """Snapshot names and file identities, including incomplete installations.

    Never expand user-supplied paths, glob by prefix, descend through a link,
    include a download archive or touch the offline copy beside the executable.
    """
    model = CAT.get(key)
    if (
        not model
        or Path(model.file).name != model.file
        or model.file in ("", ".", "..")
    ):
        raise ValueError("Неизвестная модель.")
    root = local_directory(root)
    if root.name not in ("models", "AKI-models"):
        raise ValueError("Удаление доступно только из папки моделей AKI.")
    dest = root / model.file
    if (
        builtin
        and key == "Silero TTS"
        and (dest == builtin or (Path(builtin).is_file() and dest.samefile(builtin)))
    ):
        raise ValueError("Встроенный голос входит в поставку AKI.")
    members = FILES.get(model.file)
    folders = {
        parent.as_posix() for name in (members or ()) for parent in Path(name).parents
    }
    entries = []
    total = 0

    def visit(path):
        nonlocal total
        item = path.lstat()
        relative = path.relative_to(dest).as_posix()
        directory = stat.S_ISDIR(item.st_mode)
        if getattr(item, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(UNSAFE)
        if directory:
            # Path.is_mount() raises NotImplementedError on Windows in
            # Python 3.11. os.path.ismount supports Windows volume roots.
            if relative not in folders or os.path.ismount(path):
                raise ValueError(UNSAFE)
            for child in sorted(path.iterdir()):
                visit(child)
        elif stat.S_ISREG(item.st_mode):
            if members is not None and relative not in members:
                raise ValueError(UNSAFE)
            total += item.st_size
        else:
            raise ValueError(UNSAFE)
        entries.append(
            (
                relative,
                directory,
                item.st_dev,
                item.st_ino,
                item.st_size,
                item.st_mtime_ns,
                item.st_ctime_ns,
            )
        )

    visit(dest)
    return LocalCopy(key, dest, total, tuple(entries))


def recycle(path):
    """Use the OS trash only. An unsupported volume must not imply permanent deletion."""
    from PySide6.QtCore import QFile

    # Qt 6.8 on Windows initializes COM and rejects non-recyclable
    # operations in its IFileOperationProgressSink::PreDeleteItem.
    # Some PySide6 6.8 wheels return only bool for the static overload
    # despite the documented tuple. Call the OS exactly once in either case.
    result = QFile.moveToTrash(str(path))
    ok = result[0] if isinstance(result, tuple) else result
    if not ok:
        raise ValueError(
            "Не удалось переместить модель в корзину. Закройте использующие её программы "
            "и проверьте, доступна ли корзина на этом диске."
        )


def _reserve(stack, lock):
    if not lock.acquire(blocking=False):
        raise ValueError(BUSY)
    stack.callback(lock.release)


def remove_copy(copy, *, permanent, engine, voice, dictation, mobile):
    """Run off the GUI thread with the same locks as inference and installation."""
    key = copy.key
    if key in MIC_MODELS and voice.capture and voice.capture.is_alive():
        raise ValueError(BUSY)
    with ExitStack() as stack:
        _reserve(stack, _lock)
        _reserve(stack, engine.lock)
        if key in SPEECH_INPUT:
            _reserve(stack, mobile.voice_slot)
            _reserve(stack, voice.rec.guard)
        elif key == GIGA:
            _reserve(stack, dictation.lock)
        elif key == "Silero TTS":
            _reserve(stack, voice.speech_lock)
        elif key.startswith("Qwen3 "):
            _reserve(stack, engine.ai.lock)

        if inspect_copy(voice.root, key, voice.builtin) != copy:
            raise ValueError(CHANGED)
        if key == "Речь RU":
            voice.rec.model = None
        elif key == "Диктор":
            voice.rec.extractor = None
        elif key == "Диктор Vosk":
            voice.rec.spk = None
        elif key == "Silero TTS":
            voice.synth = None
        elif key == GIGA:
            dictation.unload()
        elif key.startswith("Qwen3 ") and engine.ai.key and engine.ai.key[0] == key:
            engine.ai.unload()

        # A worker shutdown can take time. Never act on a replacement that
        # appeared while the old model was being unloaded.
        if inspect_copy(voice.root, key, voice.builtin) != copy:
            raise ValueError(CHANGED)
        if not permanent:
            recycle(copy.path)
        else:
            # Child first, using the exact confirmed manifest. rmdir refuses
            # unexpected new files. Never apply recursive deletion to a folder.
            for relative, directory, dev, inode, size, mtime, ctime in copy.entries:
                path = copy.path / relative
                item = path.lstat()
                if (
                    path.resolve(strict=True) != path
                    or (item.st_dev, item.st_ino) != (dev, inode)
                    or getattr(item, "st_file_attributes", 0)
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or (
                        not directory
                        and (item.st_size, item.st_mtime_ns, item.st_ctime_ns)
                        != (size, mtime, ctime)
                    )
                ):
                    raise ValueError(CHANGED)
                if directory:
                    path.rmdir()
                else:
                    path.unlink()
