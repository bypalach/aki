"""Exercise the frozen program with pinned public models, outside dist."""

from pathlib import Path
import subprocess
import tempfile

from aki.models import CAT, GIGA, SPEECH_PACK, download, install
from installer.package import ROOT
from installer.voice_pack import build


def run():
    with tempfile.TemporaryDirectory(prefix="Проверка речи ") as tmp:
        # Hosted Windows may spell TEMP with an 8.3 alias (RUNNER~1).
        # Pass the canonical path to AKI's local-only directory checks.
        folder = Path(tmp).resolve(strict=True)
        models = folder / "models"
        for key in SPEECH_PACK:
            install(models, key)
        build(models, folder)
        archive = folder / "Расшифровка.tar.bz2"
        model = CAT[GIGA]
        download(model.url, archive, model.size, model.sha)
        report = folder / "speech.txt"
        probe = subprocess.run(
            [
                ROOT / "dist/AKI/AKI.exe",
                "--self-test",
                report,
                "--check-dir",
                folder,
                "--check-voice-pack",
                folder / "AKI-voice-ru.zip",
                "--check-giga",
                archive,
                "--check-long-wav",
            ],
            check=False,
            timeout=900,
            cwd=folder,
        )
        result = report.read_text(encoding="utf8").splitlines()
        for line in result:
            print(line.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
        if probe.returncode or not result or result[-1] != "PASS":
            raise RuntimeError("Offline speech diagnostics failed")
        print("PASS frozen speech / GigaAM / long WAV / cancel / TXT")


if __name__ == "__main__":
    run()
