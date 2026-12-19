"""Recognize optional local media in a fixed location, never the current directory."""

from pathlib import Path
import sys

from .models import CAT, GIGA, SPEECH_PACK

VOICE_ZIP = "AKI-voice-ru.zip"
GIGA_TAR = "AKI-GigaAM-v4.tar.bz2"


def package_path(filename):
    program = (
        Path(sys.executable)
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1] / "main.py"
    )
    folder = program.parent / "offline"
    path = folder / filename
    try:
        if (
            folder.is_symlink()
            or path.is_symlink()
            or not path.is_file()
            or path.resolve().parent != program.parent.resolve() / "offline"
        ):
            return None
    except (OSError, RuntimeError):
        return None
    return path


def bundled(keys):
    """Return a candidate, never a trust decision. The importer still verifies it."""
    if not keys:
        return None
    if keys == (GIGA,):
        return package_path(GIGA_TAR)
    if keys == ("Диктор Vosk",):
        return package_path(CAT["Диктор Vosk"].file + ".zip")
    if len(keys) == 1 and CAT[keys[0]].file.endswith(".gguf"):
        return package_path(CAT[keys[0]].file)
    if set(keys) <= set(SPEECH_PACK):
        return package_path(VOICE_ZIP)
    return None


def zip_keys(path):
    try:
        for k in ("Речь RU", "Диктор Vosk"):
            if path.stat().st_size == CAT[k].size:
                return (k,)
    except OSError:
        pass
    return SPEECH_PACK
