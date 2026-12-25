"""Test the actual Inno image on a disposable Windows account, e.g. a hosted CI VM.

This is a real per-user install. It is never run by pytest. Refuse an existing
installation or autostart entry. Use a new directory and a temporary data root.
The only uninstaller started is the one created inside that directory.
"""

import argparse
import hashlib
import os
import re
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

import numpy as np

from aki import __version__
from aki.conversation import Conversation
from aki.profile import WESPEAKER_DIM, GuestProfile, Profile
from aki.storage import Store
from aki.transfers import fetch
from checks.windows_launch import show
from installer.package import ROOT, documents, items

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{A3D90C3F-281E-40B8-B534-D57026836AE5}_is1"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
FLAGS = ["/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES", "/NOCLOSEAPPLICATIONS"]

# Pin both published baselines. Never execute an image from a moving "latest" URL.
BASELINES = {
    "0.1.11": {
        "AKI-Setup.exe": (
            210500136,
            "3954d392938238668e87dff400f690d71008cd6673b5224079eb9f137eb945eb",
        ),
        "AKI-Check.ps1": (
            404268,
            "351a755813f04e9ea96aa235cc27b879dcb608b27ec6c2d1b8b57025931cd10d",
        ),
    },
    "0.1.12": {
        "AKI-Setup.exe": (
            210592038,
            "758f5f2c57a6ead2f4d03581b680186c51aeb1c27f1d8012aebd19c10c10c6ec",
        ),
        "AKI-Check.ps1": (
            404268,
            "e3d016bcb440ffbf8eb2d9c1c5d981911410d9074f49dcf9e96d434d012af84b",
        ),
    },
}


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
        Path(os.environ["LOCALAPPDATA"]) / "AKI",
        Path(os.environ["LOCALAPPDATA"]) / "Programs/AKI",
        Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/AKI",
    )
    if any(path.exists() for path in paths):
        raise SystemExit(
            "Existing AKI data, shortcuts or program directory. Use a fresh account."
        )


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def published_baseline(folder, version):
    """Use the exact released installer. Read the pinned verifier as data only."""
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
    ):
        raise SystemExit("Install the published baseline on a disposable runner only.")
    pins = BASELINES[version]
    url = f"https://github.com/bypalach/aki/releases/download/v{version}/"
    for name, (size, digest) in pins.items():
        fetch([url + name], folder / name, size, digest, lambda *_: None)
    script = (folder / "AKI-Check.ps1").read_text(encoding="utf-8-sig")
    manifest = {
        name: bytes.fromhex(digest)
        for digest, name in re.findall(r"^([0-9a-f]{64})  (.+)$", script, re.MULTILINE)
    }
    if not {"AKI.exe", "offline/v4_ru.pt"} <= manifest.keys():
        raise ValueError("Released manifest is missing the application or voice.")
    return folder / "AKI-Setup.exe", manifest


def verify_version(exe, release):
    import win32api

    fields = win32api.GetFileVersionInfo(str(exe), "\\")
    ms, ls = fields["FileVersionMS"], fields["FileVersionLS"]
    actual = (ms >> 16, ms & 65535, ls >> 16, ls & 65535)
    if actual != (*map(int, release.split(".")), 0):
        raise RuntimeError(f"Version mismatch for {exe.name}: {actual} vs {release}")
    print("OK file version", exe.name, release, flush=True)


def verify_tree(installation, expected):
    for path, checksum in expected.items():
        if sha(installation / path) != checksum:
            raise RuntimeError("Installed file differs from build: " + path)
    present = {name for _, name in items(installation, ("**/*",))}
    extra = present - expected.keys() - {"unins000.exe", "unins000.dat", "unins000.msg"}
    if extra:
        raise RuntimeError(f"Unexpected files after install: {sorted(extra)[:5]}")
    print("Verified files by SHA-256:", len(expected), flush=True)


def seed_data(root):
    """Synthetic data only. This fixture and its DPAPI keys stay on the test VM."""
    with closing(Store(root)) as db:
        for key, value in {
            "owner": "Тест",
            "verify": True,
            "threshold": 68,
            "tray": False,
            "speak": False,
            "hot_enabled": False,
            "onboarded": True,
            "anim": False,
            "hard_mute": True,
            "stt_backup": "small",
            "keep_dialog": True,
        }.items():
            db.set(key, value)
        db.add("memory", "Факт")
        Conversation(db).add(0, "Вопрос", "Ответ")
        profile = Profile(db)
        samples = np.full(64000, 0.1, dtype="f")
        vector = np.ones(WESPEAKER_DIM, dtype="f")
        for _ in range(3):
            profile.enroll(
                samples,
                {
                    "spk": vector,
                    "spk_noise": np.arange(WESPEAKER_DIM),
                    "spk_frames": 350,
                },
            )
        guest = GuestProfile(db, 1)
        for _ in range(3):
            guest.enroll(samples, {"spk": np.arange(WESPEAKER_DIM), "spk_frames": 350})
        guest.configure(True, 73)
        directory = root / "models"
        directory.mkdir(exist_ok=True)
        (directory / "Маркер.txt").write_text("local", encoding="utf-8")
        documents = root / "Documents"
        documents.mkdir(exist_ok=True)
        with (documents / "Проверка.txt").open("x", encoding="utf-8") as f:
            f.write("Черновик")


def verify_data(root):
    with closing(Store(root)) as db:
        if (
            db.get("owner") != "Тест"
            or db.get("verify") is not True
            or db.get("hard_mute") is not True
            or db.get("threshold") != 68
            or db.get("stt_backup") != "small"
            or (root / "models/Маркер.txt").read_text(encoding="utf-8") != "local"
            or [r[1] for r in db.rows("memory")] != ["Факт"]
            or (root / "Documents/Проверка.txt").read_text(encoding="utf-8")
            != "Черновик"
        ):
            raise RuntimeError(
                "The temporary settings, document or memory did not survive."
            )
        chat = Conversation(db)
        if not db.get("keep_dialog") or [m["content"] for m in chat.history] != [
            "Вопрос",
            "Ответ",
        ]:
            raise RuntimeError("Could not decrypt the temporary conversation.")
        profile = Profile(db)
        guest = GuestProfile(db, 1)
        vector = np.arange(WESPEAKER_DIM)
        if guest.settings() != (True, 73) or not np.allclose(
            guest.load(), vector / np.linalg.norm(vector)
        ):
            raise RuntimeError("The protected guest profile or settings changed.")
        expected = np.full(WESPEAKER_DIM, 1 / np.sqrt(WESPEAKER_DIM))
        if not np.allclose(profile.load(), expected) or np.allclose(
            profile.load(noisy=True), expected
        ):
            raise RuntimeError("Could not restore both DPAPI speaker references.")


def run(previous=None, live_models=False, published=None):
    guard()
    dist = ROOT / "dist"
    setup = dist / "AKI-Setup.exe"
    entries = [*items(ROOT, documents()), *items(dist / "AKI", ("**/*",))]
    expected = {name: sha(path) for path, name in entries}
    if "AKI.exe" not in expected or not setup.is_file():
        raise FileNotFoundError("Build AKI before running this check.")
    prior_version = published or "0.1.3"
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
        root = Path(folder).resolve(strict=True)
        if published:
            prior_setup, prior = published_baseline(root, prior_version)
            verify_version(prior_setup, prior_version)
        dest = root / "Тест установки"
        data = root / "Local/AKI"
        seed_data(data)
        verify_data(data)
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
            if previous or published:
                steps = [
                    ("baseline", prior_setup, prior),
                    ("upgrade", setup, expected),
                    ("reinstall", setup, expected),
                    ("rollback", prior_setup, prior),
                ]
            for step, image, manifest in steps:
                if step == "rollback":
                    if (
                        not uninstall.is_file()
                        or not uninstall.resolve().is_relative_to(root.resolve())
                    ):
                        raise RuntimeError("Missing local uninstaller")
                    # Remove new-only files before restoring the previous image.
                    subprocess.run(
                        [str(uninstall), *FLAGS], env=env, check=True, timeout=180
                    )
                    wait_removed(dest)
                    verify_data(data)
                arguments[0] = str(image)
                if (
                    published
                    and step in ("baseline", "rollback")
                    and sha(image).hex() != BASELINES[prior_version][image.name][1]
                ):
                    raise RuntimeError("Published installer changed before launch.")
                subprocess.run(arguments, env=env, check=True, timeout=300)
                verify_tree(dest, manifest)
                release = (
                    prior_version if step in ("baseline", "rollback") else __version__
                )
                verify_version(dest / "AKI.exe", release)
                verify_version(image, release)
                verify_data(data)
                print("OK", step, flush=True)
                if previous or published:
                    # Open the same protected fixture with both installed
                    # versions. --self-test alone uses its own empty Store.
                    show(dest / "AKI.exe", data.parent)
                    verify_data(data)
                    print(
                        "OK desktop / settings / memory / DPAPI voice and chat / TXT",
                        flush=True,
                    )
                if step != "reinstall":
                    report = root / "report.txt"
                    report.unlink(missing_ok=True)
                    command = [
                        str(dest / "AKI.exe"),
                        "--self-test",
                        str(report),
                        "--check-panel",
                        "--check-document",
                        str(dest / "docs/AKI-guide-ru.pdf"),
                    ]
                    if release == __version__ or published:
                        command.append("--check-builtin")
                    online = live_models and step == "install"
                    if online:
                        command += [
                            "--check-dir",
                            str(dest.parent),
                            "--check-live-models",
                        ]
                    probe = subprocess.run(
                        command,
                        check=False,
                        env=env,
                        cwd=dest,
                        timeout=3000 if online else 300,
                    )
                    result = report.read_text(encoding="utf8").splitlines()
                    if probe.returncode or not result or result[-1] != "PASS":
                        for line in result[-8:]:
                            print(
                                line.encode("ascii", "backslashreplace").decode(
                                    "ascii"
                                ),
                                flush=True,
                            )
                        raise RuntimeError(
                            "Installed application did not pass self-test."
                        )
                    for line in result:
                        if line.startswith(
                            (
                                "OK offline default Russian voice",
                                "OK installed online",
                                "OK Qwen3",
                            )
                        ):
                            print(line, flush=True)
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--previous", type=Path, help="Built 0.1.3 checkout for upgrade and rollback"
    )
    for version in BASELINES:
        mode.add_argument(
            "--published-" + version.replace(".", ""),
            action="store_const",
            dest="published",
            const=version,
            help=f"Test upgrade and rollback using the pinned {version} release",
        )
    mode.add_argument(
        "--live-models",
        action="store_true",
        help="Download Vosk RU and Qwen3 1.7B in a temporary profile",
    )
    args = parser.parse_args()
    run(args.previous, args.live_models, args.published)
