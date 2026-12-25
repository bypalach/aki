"""Run from the project root with 64-bit Windows Python."""

import os, sys
from pathlib import Path
from PyInstaller.__main__ import run
from resources import project_modules, version_file

if sys.platform != "win32" or sys.maxsize < 2**32:
    raise SystemExit("Use Python x64 on Windows")
root = Path(__file__).resolve().parent.parent
os.chdir(root)
args = [
    "main.py",
    "--name=AKI",
    "--windowed",
    "--manifest=installer/AKI.manifest",
    f"--version-file={version_file(root)}",
    "--onedir",
    "--noconfirm",
    "--noupx",
    "--clean",
    "--add-data=aki/phone.html;aki",
    "--collect-all=vosk",
    # Running installer/freeze.py puts installer on sys.path at spec creation.
    # Enumerate local modules explicitly, including standalone CLI entry points.
    *(f"--hidden-import={name}" for name in project_modules(root)),
    "--collect-all=soxr",
    "--collect-all=ctranslate2",
    "--collect-all=tokenizers",
    "--collect-all=av",
    "--collect-submodules=faster_whisper",
    "--copy-metadata=faster-whisper",
    "--copy-metadata=huggingface-hub",
    "--copy-metadata=ctranslate2",
    "--collect-data=pymorphy3_dicts_ru",
    "--collect-submodules=pymorphy3.lang.ru",
    "--collect-all=sherpa_onnx",
    "--collect-all=llama_cpp",
    "--collect-all=_sounddevice_data",
    "--collect-all=uvicorn",
    "--collect-all=winrt",
    "--hidden-import=win32crypt",
    "--hidden-import=win32timezone",
    "--hidden-import=pycaw.pycaw",
    "--exclude-module=pytest",
    "--exclude-module=tkinter",
    "--exclude-module=PySide6.QtQml",
    "--exclude-module=PySide6.QtQuick",
    "--exclude-module=PySide6.QtWebEngineCore",
    "--copy-metadata=llama-cpp-python",
    "--copy-metadata=torch",
    "--copy-metadata=vosk",
]
if (root / "installer/aki.ico").exists():
    args.append("--icon=installer/aki.ico")
import PySide6

for dll in Path(PySide6.__file__).parent.glob("msvcp140*.dll"):
    args.append(f"--add-binary={dll};.")
run(args)


def notices():
    """Carry third-party notices alongside the dynamic libraries."""
    import importlib.metadata as metadata
    import shutil

    destination = root / "dist" / "AKI" / "licenses"
    shutil.copytree(root / "licenses", destination, dirs_exist_ok=True)
    license_file = Path(sys.base_prefix) / "LICENSE.txt"
    if license_file.exists():
        shutil.copyfile(license_file, destination / "Python.txt")
    for dist in metadata.distributions():
        for file in dist.files or ():
            if not any(".dist-info" in s for s in file.parts):
                continue
            if ".." in file.parts or file.is_absolute():
                continue
            if not (
                file.name.lower().startswith(
                    ("license", "copyright", "notice", "copying")
                )
                or "licenses" in file.parts
            ):
                continue
            original = Path(dist.locate_file(file))
            if original.is_file():
                dest = destination / file
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original, dest)


notices()

from verify import verify_package

verify_package(root)
