import pytest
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


def test_voice_pack_controls(qtbot, tmp_path, monkeypatch):
    from aki.models import SPEECH_PACK, CAT

    seen = []

    def transfer(path, name, callback):
        seen.append(name)
        size = CAT[name].size
        callback(size, size)

    monkeypatch.setattr("aki.ui.download_model", transfer)
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.pack_button.click()
    qtbot.waitUntil(lambda: not w.downloading)
    assert tuple(seen) == SPEECH_PACK
    assert w.progress.value() == 100 and "SHA-256" in w.model_status.text()
    assert w.pack_button.isEnabled() and not w.pause_button.isEnabled()


def test_corrupt_model_no_implicit_network(qtbot, tmp_path, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr("aki.ui.valid", lambda *args, full=False: not full)
    loader = Mock()
    monkeypatch.setattr("aki.ui.download_model", loader)
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    b = w.model_buttons["Qwen3 8B"]
    assert b.text() == "Проверить"
    b.click()
    qtbot.waitUntil(lambda: not w.downloading)
    loader.assert_not_called()
    assert b.text() == "Восстановить"
    b.click()
    qtbot.waitUntil(lambda: not w.downloading)
    loader.assert_called_once()


def test_edit_appointment(qtbot, tmp_path, qapp):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit, QDateTimeEdit

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.kind.setCurrentIndex(w.kind.findData("alarm"))

    def interact():
        dialog = qapp.activeModalWidget()
        dialog.findChild(QPlainTextEdit).setPlainText("Урок")
        when = dialog.findChild(QDateTimeEdit)
        when.setDateTime(when.dateTime().addDays(1))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()

    QTimer.singleShot(10, interact)
    w.edit_record(True)
    before = w.db.rows("alarm")[0]
    assert before[1] == "Урок"
    w.records.setCurrentRow(0)
    QTimer.singleShot(10, interact)
    w.edit_record(False)
    after = w.db.rows("alarm")[0]
    assert before[0] == after[0] and after[2] > before[2]


def test_hidden_widget_and_mic(qtbot, tmp_path, qapp):
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    qapp.processEvents()
    assert w.core.timer.isActive() and not w.floating.timer.isActive()
    w.toggle_widget()
    w.event_received("mic", "continuous")
    assert w.floating.timer.isActive() and w.floating.mic == "continuous"
    w.toggle_widget()
    w.navigate(1)
    assert not w.core.timer.isActive() and not w.floating.timer.isActive()
    w.hard_mute()
    w.event_received("mic", "off")
    assert w.voice.cancel.is_set() and w.db.get("hard_mute")
    assert w.floating.mic == "off"
    w.toggle_mic()
    assert w.stack.currentIndex() == 9 and w.db.get("hard_mute")
    w.hide()


def test_screen_hides_aki(qtbot, tmp_path, qapp, monkeypatch):
    from PIL import Image

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    w.toggle_widget()
    qapp.processEvents()
    w.engine.confirm = lambda *_: True
    seen = []

    def capture():
        seen.append(True)
        return Image.new("RGB", (32, 32))

    monkeypatch.setattr("PIL.ImageGrab.grab", capture)
    w.submit("сделай скриншот")
    qtbot.waitUntil(lambda: not w.isVisible() and not w.floating.isVisible())
    qtbot.waitUntil(lambda: not w.busy)
    assert w.isVisible() and w.floating.isVisible() and seen == [True]
    assert len(list((tmp_path / "Documents").glob("*.png"))) == 1
    w.floating.close()
    w.hide()


@pytest.mark.parametrize("size", [(740, 470), (860, 610), (1180, 800)])
def test_responsive_window(qtbot, tmp_path, qapp, size):
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.resize(*size)
    w.show()
    for i in (0, 5, 9):
        w.wizard(i)
        qapp.processEvents()
        assert (w.width(), w.height()) == size
        assert w.nav[0].accessibleName() == "Главная"
        if i != 5:
            assert w.core.geometry().bottom() < w.state_text.geometry().top()
            assert w.controls.geometry().bottom() < w.centralWidget().height()
    w.hide()


def test_error_timers_stop_with_window(qtbot, tmp_path, qapp):
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.error("Микрофон недоступен")
    assert w.error_timer.isActive() and w.notice_timer.isActive()
    w.close()
    assert not w.error_timer.isActive() and not w.notice_timer.isActive()
