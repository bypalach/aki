"""Run the source tests and the matching portable build on a disposable Windows 11 PC."""

import argparse
import ctypes
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from aki import __version__
from checks.windows_installer import guard, verify_version
from checks.windows_launch import run as desktop
from checks.windows_speech import check_frozen, check_interruption
from installer.package import ROOT


def require_client(version, machine, wine):
    if (
        wine
        or version.major != 10
        or version.build < 22000
        or version.product_type != 1
        or machine.upper() != "AMD64"
    ):
        raise SystemExit(
            "Requires a Windows 11 x64 client. Server and Wine do not qualify."
        )


def verify_suite(report):
    cases = list(ElementTree.parse(report).iter("testcase"))
    if any(
        case.find(tag) is not None
        for case in cases
        for tag in ("skipped", "failure", "error")
    ):
        raise RuntimeError("Unexpected skips or failures in pytest.")
    if not any(case.get("name") == "test_phone_browser" for case in cases):
        raise RuntimeError("The Chromium test did not run.")
    print("PASS pytest / Chromium /", len(cases), "tests", flush=True)


def run(options):
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 11)
        or sys.maxsize < 2**32
    ):
        raise SystemExit("Requires Windows 11 and 64-bit CPython 3.11.")
    version = sys.getwindowsversion()
    require_client(
        version, platform.machine(), hasattr(ctypes.windll.ntdll, "wine_get_version")
    )
    guard()
    exe = (options.app_dir / "AKI.exe").resolve(strict=True)
    guide = (exe.parent / "docs/AKI-guide-ru.pdf").resolve(strict=True)
    browser = options.browser.resolve(strict=True)
    if options.giga:
        archive = options.giga.resolve(strict=True)
        voice_zip = options.voice_pack.resolve(strict=True)
    verify_version(exe, __version__)
    print(
        "AKI",
        __version__,
        "/ Windows client build",
        version.build,
        "/ Python",
        platform.python_version(),
        flush=True,
    )
    with tempfile.TemporaryDirectory(prefix="AKI-client-") as tmp:
        root = Path(tmp).resolve(strict=True)
        folder = root / "Проверка на Windows"
        folder.mkdir()
        env = dict(
            os.environ,
            AKI_BROWSER=str(browser),
            QT_QPA_PLATFORM="offscreen",
            LOCALAPPDATA=str(root),
        )
        xml = root / "pytest.xml"
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--junitxml", xml],
            cwd=ROOT,
            env=env,
            check=True,
            timeout=900,
        )
        verify_suite(xml)
        report = folder / "basic.txt"
        subprocess.run(
            [
                exe,
                "--self-test",
                report,
                "--check-dir",
                folder,
                "--check-panel",
                "--check-builtin",
                "--check-document",
                guide,
            ],
            cwd=folder,
            env=env,
            check=True,
            timeout=240,
        )
        if report.read_text("utf-8").splitlines()[-1:] != ["PASS"]:
            raise RuntimeError("Portable self-test failed.")
        print("PASS portable / bundled voice only / HTTPS / PDF", flush=True)
        desktop(exe)
        if options.giga:
            check_interruption(folder, archive)
            check_frozen(exe, folder, voice_zip, archive)
        else:
            print("NOT TESTED: real voice archives, long WAV and speech cancellation")
    print(
        "PASS Windows client software checks. Installer cycle and physical device checks are separate."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-account", action="store_true", required=True)
    parser.add_argument(
        "--app-dir", type=Path, required=True, help="Extracted portable AKI folder"
    )
    parser.add_argument(
        "--browser",
        type=Path,
        required=True,
        help="Chrome, Chromium or Edge executable",
    )
    parser.add_argument("--voice-pack", type=Path)
    parser.add_argument("--giga", type=Path)
    args = parser.parse_args()
    if bool(args.voice_pack) != bool(args.giga):
        parser.error("Supply --voice-pack and --giga together")
    run(args)
