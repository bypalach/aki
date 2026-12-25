from contextlib import closing
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from aki.storage import Store
from aki.ui import Window


@pytest.fixture
def window(qtbot, tmp_path):
    with closing(Store(tmp_path)) as db:
        w = Window(db, boot=False)
        qtbot.addWidget(w)
        w.show()
        yield w
        w.hide()


@pytest.mark.parametrize(
    "tool,tab,title",
    [
        ("lab", 0, "Голосовой центр"),
        ("lab", 2, "Голосовой центр"),
        ("lab", 3, "Голосовой центр"),
        ("users", 0, "Дополнительные"),
        ("dictionary", 0, ""),
        ("whisper", 0, "Whisper"),
    ],
)
def test_real_dialog(window, tool, tab, title):
    seen = []
    window.voice.pool.limited = True

    def inspect():
        dialog = QApplication.activeModalWidget()
        if dialog:
            seen.append(
                (
                    dialog is window.speech_tool,
                    dialog.windowTitle(),
                    dialog.tabs.currentIndex() if tool == "lab" else 0,
                )
            )
            dialog.reject()

    QTimer.singleShot(20, window, inspect)
    window.speech_dialog(tool, tab)
    assert len(seen) == 1 and seen[0][0] and title in seen[0][1] and seen[0][2] == tab
    assert window.speech_tool is None
    assert window.voice.capture is None
    if tool == "lab":
        assert not window.voice.pool.limited


def test_exclusive(window):
    window.error = Mock()
    window.microphone = "continuous"
    window.speech_dialog("lab")
    assert window.error.called and window.speech_tool is None


def test_unavailable_mobile_adapter(monkeypatch):
    from aki.mobile import adapters

    monkeypatch.setattr("psutil.net_if_stats", Mock(side_effect=PermissionError()))
    assert adapters() == []


@pytest.mark.parametrize("tool", ["users", "lab"])
def test_modal_exit_cancels_native_work(window, tool, monkeypatch, qtbot):
    import threading

    from aki.speech.lab_ui import LabDialog
    from aki.speech.users_ui import UsersDialog

    entered = threading.Event()
    workers = []
    done = Mock()
    dialogs = []

    def early_exit(dialog):
        dialogs.append(dialog)

        def run():
            workers.append(threading.current_thread())
            entered.set()
            dialog.cancel.wait(5)

        start = dialog.work if tool == "lab" else dialog.run
        start(run, done)
        assert entered.wait(3)
        # Like ending the nested Qt loop before QDialog.reject was called.

    monkeypatch.setattr(LabDialog if tool == "lab" else UsersDialog, "exec", early_exit)
    try:
        window.speech_dialog(tool)
        assert dialogs[0].cancel.is_set()
        assert not workers[0].daemon
    finally:
        dialogs[0].cancel.set()
        workers[0].join(3)
    assert not workers[0].is_alive()
    qtbot.waitUntil(lambda: not dialogs[0].busy)
    done.assert_not_called()
