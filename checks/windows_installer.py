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


def run(previous=None):
    guard()
    dist = ROOT / "dist"
    setup = dist / "AKI-Setup.exe"
    entries = [*items(ROOT, documents()), *items(dist / "AKI", ("**/*",))]
    expected = {name: sha(path) for path, name in entries}
    if "AKI.exe" not in expected or not setup.is_file():
        raise FileNotFoundError("Build AKI before running this check.")
    if previous:
        prior_dist = previous.resolve() / "dist"
        prior_setup = prior_dist / setup.name
        prior = {name: sha(path) for path, name in items(previous, documents())}
        prior.update(
            {name: sha(path) for path, name in items(prior_dist / "AKI", ("**/*",))}
        )
        if (
            not prior_setup.is_file()
            or "AKI.exe" not in prior
            or prior["AKI.exe"] == expected["AKI.exe"]
        ):
            raise ValueError("Build a distinct previous version first.")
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
            steps = [("install", setup, expected), ("reinstall", setup, expected)]
            if previous:
                steps = [
                    ("baseline", prior_setup, prior),
                    ("upgrade", setup, expected),
                    ("reinstall", setup, expected),
                    ("rollback", prior_setup, prior),
                ]
            for step, image, manifest in steps:
                if step == "rollback":
                    if not uninstall.is_file() or not uninstall.resolve().is_relative_to(root.resolve()):
                        raise RuntimeError("Missing local uninstaller")
                    # Remove new-only files before restoring the previous image.
                    subprocess.run(
                        [str(uninstall), *FLAGS], env=env, check=True, timeout=180
                    )
                    wait_removed(dest)
                    verify_data(data)
                arguments[0] = str(image)
                subprocess.run(arguments, env=env, check=True, timeout=300)
                verify_tree(dest, manifest)
                verify_data(data)
                print("OK", step, flush=True)
                if step != "reinstall":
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
        wait_removed(dest)
        verify_data(data)
        print("PASS", " / ".join(s[0] for s in steps), "/ uninstall / local data")


def wait_removed(dest):
    deadline = time.monotonic() + 10
    while dest.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    if dest.exists():
        raise RuntimeError("Program files left after uninstall.")
    guard()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-account", action="store_true", required=True)
    parser.add_argument(
        "--previous", type=Path, help="Built 0.1.3 checkout for upgrade and rollback"
    )
    run(parser.parse_args().previous)
