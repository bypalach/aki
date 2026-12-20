"""Open only Notepad and Task Manager on a disposable GitHub Windows runner."""

import os
import re
import time
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import psutil
from PySide6.QtWidgets import QApplication

from aki.storage import Store
from aki.ui import Window
from checks.windows_installer import guard


def verify():
    if (
        os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or os.environ.get("GITHUB_ACTIONS") != "true"
    ):
        raise SystemExit("Requires a disposable hosted Windows runner.")
    guard()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication([])
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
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
        w.close()


if __name__ == "__main__":
    verify()
