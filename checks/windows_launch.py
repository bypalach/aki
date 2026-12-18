"""Start two real desktop sessions with an isolated data folder and close only the child window."""

from pathlib import Path
import os, argparse, subprocess, tempfile, time
from contextlib import closing

from aki.storage import Store


def show(exe, appdata, capture=None):
    import win32gui, win32process, psutil

    env = dict(os.environ, LOCALAPPDATA=str(appdata), QT_QPA_PLATFORM="windows")
    child = subprocess.Popen([str(exe)], cwd=exe.parent, env=env)
    try:
        windows = []

        def target(hwnd, _):
            if win32process.GetWindowThreadProcessId(hwnd)[1] != child.pid:
                return
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(
                hwnd
            ).startswith("AKI  "):
                windows.append(hwnd)

        deadline = time.monotonic() + 55
        while not windows and time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError("AKI exited before displaying the main window")
            win32gui.EnumWindows(target, None)
            if not windows:
                time.sleep(0.2)
        if not windows:
            raise RuntimeError("Window timeout")
        handle = windows[0]
        time.sleep(4)
        if not win32gui.IsWindow(handle):
            raise RuntimeError("Window closed during startup")
        print(
            "Visible window, RSS MiB",
            psutil.Process(child.pid).memory_info().rss // 1048576,
            flush=True,
        )
        if capture:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance() or QApplication([])
            image = app.primaryScreen().grabWindow(handle)
            if image.isNull() or not image.save(str(capture)):
                raise RuntimeError("Screenshot failed")
        if win32process.GetWindowThreadProcessId(handle)[1] != child.pid:
            raise RuntimeError("Window changed")
        win32gui.PostMessage(handle, 16, 0, 0)
        if child.wait(timeout=15) != 0:
            raise RuntimeError("Nonzero exit code")
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=10)


def run(exe, capture=None):
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        root = folder / "AKI"
        with closing(Store(root)) as db:
            db.set("tray", False)
            db.set("hot_enabled", False)
            db.set("quiet", True)
            db.add("memory", "Тестовая запись")
        show(exe, folder, capture)
        with closing(Store(root)) as db:
            assert db.get("quiet") and db.rows("memory")[0][1] == "Тестовая запись"
            assert not (root / "desktop.lock").exists()
            db.set("onboarded", True)
            db.set("anim", False)
        show(exe, folder)
        print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    run(args.executable.resolve(strict=True), args.capture)
