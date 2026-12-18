"""Exercise the frozen program with pinned public models, outside dist."""

import subprocess
import sys
import tempfile
from pathlib import Path

from aki.giga_pack import install_archive
from aki.models import CAT, GIGA, SPEECH_PACK, download, install, valid
from checks.voice_pipeline import check as check_voice
from installer.package import ROOT
from installer.voice_pack import build


def check_interruption(folder, archive):
    """Cancel after archive verification, during extraction, and retry in place."""

    def cancel(n, total):
        if n * 100 > total * 12:
            raise InterruptedError("Simulated stop during extraction")

    models = folder / "Повторный импорт"
    models.mkdir()
    try:
        install_archive(models, archive, cancel)
    except InterruptedError:
        if any(models.iterdir()) or not archive.is_file():
            raise RuntimeError(
                "Cancelled import left data behind or removed its source"
            )
    else:
        raise RuntimeError("GigaAM import was not interrupted")
    install_archive(models, archive)
    if not valid(models, GIGA, full=True):
        raise RuntimeError("GigaAM failed verification after retry")
    print(
        "PASS GigaAM / interrupted extraction / cleanup / retry / SHA-256", flush=True
    )


def check_frozen(exe, folder, voice_zip, archive):
    report = folder / "speech.txt"
    probe = subprocess.run(
        [
            exe,
            "--self-test",
            report,
            "--check-dir",
            folder,
            "--check-voice-pack",
            voice_zip,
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
    print("PASS frozen speech / GigaAM / long WAV / cancel / TXT", flush=True)


def run():
    with tempfile.TemporaryDirectory(prefix="AKI-speech-") as tmp:
        # Hosted Windows may spell TEMP with an 8.3 alias (RUNNER~1).
        # Pass the canonical path to AKI's local-only directory checks.
        root = Path(tmp).resolve(strict=True)
        folder = root / "Проверка речи"
        folder.mkdir()
        models = root / "models"
        for key in SPEECH_PACK:
            install(models, key)
        build(models, folder)
        archive = folder / "Расшифровка.tar.bz2"
        model = CAT[GIGA]
        download(model.url, archive, model.size, model.sha)
        check_frozen(
            ROOT / "dist/AKI/AKI.exe", folder, folder / "AKI-voice-ru.zip", archive
        )
        check_interruption(folder, archive)
        # On Windows this uses real DPAPI, synthetic utterances, a mock
        # desktop and a loopback-only HTTPS endpoint.
        check_voice(models, phone=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    run()
