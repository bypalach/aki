"""Test the actual Inno image on a disposable Windows account, e.g. a hosted CI VM.

This is a real per-user install. It is never run by pytest. Refuse an existing
installation or autostart entry. Use a new directory and a temporary data root.
The only uninstaller started is the one created inside that directory.
"""

import argparse
from contextlib import closing
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import time

from aki.storage import Store
from installer.package import ROOT, documents, items

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{A3D90C3F-281E-40B8-B534-D57026836AE5}_is1"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
FLAGS = ["/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES", "/NOCLOSEAPPLICATIONS"]


def guard():
    if os.name != "nt":
        raise SystemExit("This acceptance check requires Windows.")
    import winreg

    for parent in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(parent, UNINSTALL, 0, winreg.KEY_READ | view):
                    raise SystemExit("Existing AKI install. Use an empty VM instead.")
            except FileNotFoundError:
                pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            winreg.QueryValueEx(key, "AKI")
            raise SystemExit("Existing AKI startup entry. Use an empty VM instead.")
    except FileNotFoundError:
        pass
    paths = (
        Path(os.environ["LOCALAPPDATA"]) / "Programs/AKI",
        Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/AKI",
    )
    if any(path.exists() for path in paths):
        raise SystemExit("Existing AKI shortcuts or program directory.")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def verify_tree(installation, expected):
    for path, checksum in expected.items():
        if sha(installation / path) != checksum:
            raise RuntimeError("Installed file differs from build: " + path)
    present = {name for _, name in items(installation, ("**/*",))}
    extra = present - expected.keys() - {"unins000.exe", "unins000.dat", "unins000.msg"}
    if extra:
        raise RuntimeError(f"Unexpected files after install: {sorted(extra)[:5]}")
    print("Verified files by SHA-256:", len(expected), flush=True)


def verify_data(root):
    with closing(Store(root)) as db:
        if db.get("owner") != "Тест" or db.rows("memory")[0][1] != "Факт":
            raise RuntimeError("The temporary owner data did not survive.")


def run():
    guard()
    dist = ROOT / "dist"
    setup = dist / "AKI-Setup.exe"
    entries = [*items(ROOT, documents()), *items(dist / "AKI", ("**/*",))]
    expected = {name: sha(path) for path, name in entries}
    if "AKI.exe" not in expected or not setup.is_file():
        raise FileNotFoundError("Build AKI before running this check.")
    with tempfile.TemporaryDirectory(prefix="AKI-") as folder:
        root = Path(folder)
        dest = root / "Тест установки"
        data = root / "Local/AKI"
        with closing(Store(data)) as db:
            db.set("owner", "Тест")
            db.add("memory", "Факт")
        env = dict(
            os.environ, LOCALAPPDATA=str(data.parent), QT_QPA_PLATFORM="offscreen"
        )
        uninstall = dest / "unins000.exe"
        arguments = [
            str(setup),
            *FLAGS,
            "/CURRENTUSER",
            "/NOICONS",
            "/MERGETASKS=!desktopicon",
            f"/DIR={dest}",
        ]
        try:
            for step in ("install", "reinstall"):
                subprocess.run(arguments, env=env, check=True, timeout=300)
                verify_tree(dest, expected)
                verify_data(data)
                print("OK", step, flush=True)
                if step == "install":
                    report = root / "report.txt"
                    command = [
                        str(dest / "AKI.exe"),
                        "--self-test",
                        str(report),
                        "--check-panel",
                        "--check-document",
                        str(dest / "docs/AKI-guide-ru.pdf"),
                    ]
                    subprocess.run(command, env=env, cwd=dest, check=True, timeout=240)
                    result = report.read_text(encoding="utf8").splitlines()
                    if not result or result[-1] != "PASS":
                        raise RuntimeError(
                            "Installed application did not pass self-test."
                        )
                    print("OK installed application / HTTPS / PDF", flush=True)
        finally:
            if uninstall.is_file() and uninstall.resolve().is_relative_to(
                root.resolve()
            ):
                subprocess.run(
                    [str(uninstall), *FLAGS], env=env, check=True, timeout=180
                )
        deadline = time.monotonic() + 10
        while dest.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        if dest.exists():
            raise RuntimeError("Program files left after uninstall.")
        guard()
        verify_data(data)
        print("PASS install / reinstall / uninstall / local data")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-account", action="store_true", required=True)
    parser.parse_args()
    run()
