"""Build the optional offline package from previously verified local models."""

from argparse import ArgumentParser
from pathlib import Path
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aki.models import CAT, SPEECH_PACK, valid
from aki.speech_pack import NOTICES, expected_members, install_pack


def build(models, output):
    for key in SPEECH_PACK:
        if not valid(models, key, full=True):
            raise ValueError("Not installed or failed checksum: " + key)
    output.mkdir(parents=True, exist_ok=True)
    destination = output / "AKI-voice-ru.zip"
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        part = Path(tmp) / "voice.zip"
        sources = []
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for name in expected_members():
                z.write(models / name.removeprefix("models/"), name)
            for key in SPEECH_PACK:
                m = CAT[key]
                sources.extend(
                    [key, m.license, m.url, f"SHA-256 original: {m.sha}", ""]
                )
            z.writestr("sources.txt", "\n".join(sources))
            z.write(ROOT / "docs/SPEECH.md", "README.md")
            for notice in NOTICES:
                if notice.startswith("licenses/"):
                    z.write(ROOT / notice, notice)
        with zipfile.ZipFile(part) as z:
            if z.testzip():
                raise RuntimeError("Invalid speech archive")
        probe = Path(tmp) / "test"
        install_pack(probe, part)
        for key in SPEECH_PACK:
            if not valid(probe, key, full=True):
                raise RuntimeError("Installed files did not match checksums")
        part.replace(destination)
    print("Verified offline speech pack", destination.name, destination.stat().st_size)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    build(args.models, args.output)
