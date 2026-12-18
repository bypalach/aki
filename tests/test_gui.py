import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from aki.ui import Window, PAGES
from aki.art import STYLE
from aki.storage import Store


def test_window(qtbot, tmp_path, qapp):
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(STYLE)
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    for i in range(len(PAGES)):
        w.navigate(i)
        qapp.processEvents()
        assert w.stack.currentIndex() == i
    w.navigate(0)
    w.submit("Аки, который час?")
    qtbot.waitUntil(lambda: not w.busy)
    assert ":" in w.reply.text()
    w.core.t0 -= 4
    w.grab().save(str(tmp_path / "home.png"))
    w.hide()


def test_wizard(qtbot, tmp_path, qapp):
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    for i in range(10):
        w.wizard(i)
        qapp.processEvents()
        assert w.step == i
    w.wizard(10)
    assert w.db.get("onboarded") is True and not w.db.get("free", False)
    assert w.microphone == "off"
    w.hide()


def test_slow_model_does_not_freeze(qtbot, tmp_path, qapp):
    import threading
    from PySide6.QtCore import QTimer

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    gate = threading.Event()

    def slow(text):
        gate.wait(2)
        return "ответ"

    w.engine.ai = slow
    w.submit("Как устроен компьютер?")
    QTimer.singleShot(30, gate.set)
    qtbot.waitUntil(lambda: not w.busy, timeout=1200)
    assert gate.is_set()
    assert w.reply.text() == "ответ"


def test_local_cancel(qtbot, tmp_path, qapp):
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtCore import QTimer
    from unittest.mock import Mock

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.engine.desktop = Mock()
    w.show()

    def cancel():
        dialog = qapp.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            dialog.reject()
        elif w.busy:
            QTimer.singleShot(10, cancel)

    QTimer.singleShot(30, cancel)
    w.submit("выключи компьютер")
    qtbot.waitUntil(lambda: not w.busy, timeout=3000)
    assert "Отменено" in w.reply.text()
    w.engine.desktop.power.assert_not_called()
    w.hide()
