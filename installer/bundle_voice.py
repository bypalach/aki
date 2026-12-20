"""Stage only the pinned, licensed Russian synthesizer in the installed app."""

from tempfile import TemporaryDirectory
from pathlib import Path

from aki.models import CAT, install, valid

TTS = "Silero TTS"
ENTRY = "offline/" + CAT[TTS].file


def stage(app: Path):
    if not (app / "AKI.exe").is_file():
        raise FileNotFoundError("Freeze AKI first")
    folder = app / "offline"
    folder.mkdir(exist_ok=True)
    if folder.is_symlink() or folder.resolve().parent != app.resolve():
        raise ValueError("Expected a local program directory")
    with TemporaryDirectory(dir=app.parent) as tmp:
        file = install(Path(tmp), TTS)
        if not valid(tmp, TTS, full=True):
            raise ValueError("Bundled Silero checksum mismatch")
        file.replace(app / ENTRY)
    print("PASS pinned Silero v4_ru / offline Russian voice")


if __name__ == "__main__":
    stage(Path(__file__).resolve().parents[1] / "dist/AKI")
