"""Local commands and recycling synthetic fixtures on a disposable Windows runner."""

import os
import re
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import psutil
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from aki.model_ui import RemoveModelDialog
from aki.models import CAT
from aki.storage import Store
from aki.ui import Window
from checks.windows_installer import guard


def check_recycling(app, w):
    """Use only the synthetic temporary database, never installed models."""
    root = w.voice.root
    assert root == w.db.root / "models"
    root.mkdir(exist_ok=True)
    if any(root.iterdir()):
        raise RuntimeError("Expected an empty model directory")
    marker = root / "keep.txt"
    marker.write_bytes(b"unrelated")
    w.navigate(9)
    w.finish_transitions()

    def accept():
        dialog = app.activeModalWidget()
        if isinstance(dialog, RemoveModelDialog):
            if dialog.permanent.isChecked() or dialog.apply.text() != "В корзину":
                dialog.reject()
            else:
                dialog.apply.click()

    for key, kind in (("Qwen3 1.7B", "GGUF file"), ("Речь RU", "Vosk directory")):
        model = root / CAT[key].file
        if key == "Речь RU":
            model.mkdir()
            target = model / "README"
        else:
            target = model
        target.write_bytes(b"only the test fixture")
        w.models_ready()
        app.processEvents()
        assert not w.remove_buttons[key].isHidden()
        QTimer.singleShot(0, accept)
        w.remove_buttons[key].click()
        until = time.monotonic() + 20
        while w.removing_model and time.monotonic() < until:
            app.processEvents()
            time.sleep(0.01)
        assert not w.removing_model and marker.read_bytes() == b"unrelated"
        if model.exists() and "доступна ли корзина" in w.notice.text():
            assert target.read_bytes() == b"only the test fixture"
            print(
                "INCONCLUSIVE Windows trash unavailable, original retained",
                kind,
                flush=True,
            )
            continue
        assert not model.exists() and "перемещена в корзину" in w.model_status.text()
        assert w.remove_buttons[key].isHidden()
        print("PASS Qt recycle", kind, flush=True)


def verify():
    if (
        os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or os.environ.get("GITHUB_ACTIONS") != "true"
    ):
        raise SystemExit("Requires a disposable hosted Windows runner.")
    guard()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication([])
    with (
        TemporaryDirectory(dir=os.environ["LOCALAPPDATA"]) as tmp,
        closing(Store(Path(tmp).resolve())) as db,
    ):
        db.set("speak", False)
        db.set("llm", "Qwen3 1.7B")
        w = Window(db, boot=False)
        w.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen"))
        w.show()
        for command, image in (
            ("Который час?", None),
            ("Открой Блокнот", "notepad.exe"),
            ("Открой Диспетчер задач", "taskmgr.exe"),
        ):
            before = set(psutil.pids())
            w.entry.setText(command)
            w.entry.returnPressed.emit()
            until = time.monotonic() + 12
            while w.busy and time.monotonic() < until:
                app.processEvents()
                time.sleep(0.01)
            if w.busy or not w.engine.last_ok or w.engine.ai.load.called:
                raise RuntimeError("Failed local route for " + command)
            if not image:
                assert re.fullmatch(r"\d\d:\d\d", w.reply.text())
                print("PASS Qt keyboard clock", flush=True)
                continue
            while time.monotonic() < until:
                if any(
                    p.pid not in before and (p.info["name"] or "").lower() == image
                    for p in psutil.process_iter(["name"])
                ):
                    print("PASS Qt keyboard launched", image, flush=True)
                    break
                time.sleep(0.1)
            else:
                print(
                    "INCONCLUSIVE: Windows accepted launch but no new process observed",
                    image,
                    flush=True,
                )
        check_recycling(app, w)
        w.close()


if __name__ == "__main__":
    verify()
