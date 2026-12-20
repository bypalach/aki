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


def test_hidden_widget_and_mic(qtbot, tmp_path, qapp, monkeypatch):
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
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


def test_select_voice_zip_and_model_disk(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from unittest.mock import Mock

    file = tmp_path / "Голосовой набор.zip"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(file), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    loader = Mock()
    monkeypatch.setattr("aki.ui.download_model", loader)
    imported = Mock(side_effect=lambda _, archive, signal: signal(12, 12))
    monkeypatch.setattr("aki.ui.install_pack", imported)
    w = Window(Store(tmp_path / "data"), boot=False)
    qtbot.addWidget(w)
    w.local_pack_button.click()
    qtbot.waitUntil(lambda: not w.downloading)
    assert imported.call_args.args[:2] == (w.voice.root, file)
    assert w.progress.value() == 100 and "SHA-256" in w.model_status.text()
    loader.assert_not_called()
    w.choose_models_button.click()
    assert w.db.get("model_directory") == str(tmp_path / "AKI-models")
    assert "следующем" in w.folder_info.text()
    assert w.engine.ai.models_root == w.db.root / "models"
    w.default_models_button.click()
    assert not w.db.get("model_directory") and "следующем" not in w.folder_info.text()


@pytest.mark.parametrize("clear", [False, True])
def test_streamed_dialog(qtbot, tmp_path, clear):
    import threading
    from unittest.mock import Mock

    gate = threading.Event()
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.navigate(1)
    model = Mock()
    w.engine.ai.load = lambda: model

    def parts():
        for text in ["<th", "ink>Скрытая часть", "</think>", "Ответ 🎧"]:
            yield {"choices": [{"delta": {"content": text}}]}
        gate.wait(3)
        yield {"choices": [{"delta": {"content": " готов."}}]}

    model.create_chat_completion.return_value = parts()
    w.submit("Объясни термин")
    try:
        qtbot.waitUntil(lambda: "Ответ 🎧" in w.dialog.toPlainText(), timeout=2000)
        assert w.busy and "Скрытая" not in w.dialog.toPlainText()
        if clear:
            w.clear_chat()
    finally:
        gate.set()
    qtbot.waitUntil(lambda: not w.busy)
    if clear:
        assert w.dialog.toPlainText() == "" and not w.engine.chat.history
    else:
        assert w.dialog.toPlainText().count("Ответ") == 1
        assert (
            w.reply.text() == "Ответ 🎧 готов."
            and "Скрытая" not in w.dialog.toPlainText()
        )


def test_mail_editor_offline(qtbot, tmp_path, qapp, monkeypatch):
    from aki import mail
    from PySide6.QtWidgets import QPushButton, QLineEdit, QPlainTextEdit
    from PySide6.QtCore import QTimer
    from unittest.mock import Mock

    network = Mock(side_effect=AssertionError())
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", network)
    saved = []
    monkeypatch.setattr(mail, "save", lambda _, data: saved.append(data))
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)

    def fill():
        dlg = qapp.activeModalWidget()
        try:
            fields = dlg.findChildren(QLineEdit)
            assert fields[2].echoMode() == QLineEdit.Password
            for line, text in zip(
                fields,
                ["smtp.example.invalid", "sender@example.invalid", "sample-only"],
            ):
                line.setText(text)
            dlg.findChild(QPlainTextEdit).setPlainText("СЕБЕ = inbox@example.invalid")
            next(
                b for b in dlg.findChildren(QPushButton) if b.text() == "Сохранить"
            ).click()
        finally:
            if dlg.isVisible():
                dlg.reject()

    QTimer.singleShot(0, fill)
    mail.configure(w)
    assert saved[0]["people"] == {"себе": "inbox@example.invalid"}
    network.assert_not_called()


def test_capture_cancel_and_reuse(qtbot, tmp_path, monkeypatch):
    from PIL import Image
    from unittest.mock import Mock

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    w.engine.confirm = lambda *_: True
    capture = Mock(side_effect=lambda: Image.new("RGB", (16, 16)))
    monkeypatch.setattr("PIL.ImageGrab.grab", capture)
    for i in range(4):
        w.submit("Сделай снимок экрана")
        qtbot.waitUntil(lambda: w.capture_timer.isActive())
        assert not w.isVisible()
        if i % 2 == 0:
            w.stop_work()
        qtbot.waitUntil(lambda: not w.busy)
        assert w.isVisible() and not w.hidden_for_capture
        assert not w.capture_timer.isActive() and w.capture_gate is None
    assert capture.call_count == 2
    assert len(list((tmp_path / "Documents").glob("*.png"))) == 2


def test_guide_examples_and_recorder_confirmation(qtbot, tmp_path):
    from unittest.mock import Mock

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    for name, skill in w.engine.skills.items():
        assert w.engine.match(skill.example)[0] is skill, (name, skill.example)
    w.voice.record = Mock(return_value="recorded")
    w.engine.desktop = Mock()
    w.engine.confirm = Mock(return_value=False)
    text = "Включи диктофон на тридцать секунд"
    assert w.engine.run(text, "phone") == "Недоступно из этого источника."
    assert w.engine.run(text, "voice") == "Отменено."
    w.engine.confirm.assert_called_once_with(3, text)
    w.voice.record.assert_not_called()
    w.engine.confirm.return_value = True
    assert w.engine.run(text) == "recorded"
    w.voice.record.assert_called_once_with(30)
    assert not w.engine.desktop.mock_calls


def test_voice_probe_is_never_an_action(qtbot, tmp_path, monkeypatch):
    """The probe accepts even a dangerous sample without submitting it to the router."""
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    import numpy as np
    from unittest.mock import Mock
    import threading

    db = Store(tmp_path)
    db.set("hard_mute", True)
    db.set("verify", False)
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.navigate(6)
    monkeypatch.setattr("aki.ui.valid", lambda *_: True)
    w.voice.start = Mock()
    w.probe_button.click()
    assert not w.voice.start.called and w.stack.currentIndex() == 6
    w.profile.path.touch()
    ref = np.eye(128, dtype="f")[0]
    w.profile.load = lambda: ref
    w.probe_button.click()
    w.voice.start.assert_called_once_with("probe")
    assert db.get("hard_mute") and not w.probe_button.isEnabled()
    w.submit = Mock()
    w.engine.confirm = Mock()
    w.engine.desktop = Mock()
    result = dict(
        text="аки выключи компьютер", spk=ref, spk_frames=350, result=[{"conf": 0.98}]
    )

    def deliver():
        w.heard("probe", np.ones(60000, dtype="f") * 0.1, result)
        w.bus.event.emit("mic", "off")

    worker = threading.Thread(target=deliver)
    worker.start()
    worker.join(1)
    qtbot.waitUntil(lambda: "Команда не выполнялась" in w.probe_info.text())
    assert w.probe_button.isEnabled() and w.match_bar.value() == 100
    assert "Голос подтверждён" in w.probe_info.text()
    assert (
        not w.submit.called
        and not w.engine.confirm.called
        and not w.engine.desktop.mock_calls
    )
    assert (
        not db.rows("event")
        and not w.dialog.toPlainText()
        and not list(tmp_path.glob("*.wav"))
    )


def test_stop_probe_and_preserve_draft(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    from unittest.mock import Mock

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.busy = True
    w.entry.setText("Который час?")
    w.send()
    assert w.entry.text() == "Который час?"
    w.voice.stop = Mock()
    w.entry.setText("Слушай, Аки, замолчи")
    w.send()
    assert w.voice.stop.called and w.entry.text() == ""
    w.busy = False
    monkeypatch.setattr("aki.ui.valid", lambda *_: True)
    w.profile.path.touch()
    monkeypatch.setattr(w.profile, "legacy", lambda: False)
    w.voice.start = Mock()
    w.probe_button.click()
    w.event_received("mic", "probe")
    w.stop_work()
    assert w.voice.cancel.is_set() and w.db.get("hard_mute")
    w.event_received("mic", "off")
    assert "без результата" in w.probe_info.text() and w.probe_button.isEnabled()


def test_stop_cancels_local_command_queued_behind_phone(qtbot, tmp_path):
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    # Simulate a long-running request holding the serial command lock.
    with w.engine.lock:
        w.submit("поставь таймер на пять минут")
        assert w.busy
        w.stop_work()
    qtbot.waitUntil(lambda: not w.busy, timeout=2500)
    assert w.reply.text() == "Отменено."
    assert not w.db.rows("alarm")
    w.submit("посчитай 3*7")
    qtbot.waitUntil(lambda: not w.busy)
    assert w.reply.text() == "21"


def test_unreadable_voice_profile_blocks_capture_but_can_be_replaced(
    qtbot, tmp_path, monkeypatch
):
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    from unittest.mock import Mock
    from aki.profile import Profile

    db = Store(tmp_path)
    Profile(db).path.write_bytes(b"damaged")
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    assert "Запишите образцы заново" in w.sample_info.text()
    monkeypatch.setattr("aki.ui.valid", lambda *_: True)
    w.voice.start = Mock()
    w.error = Mock()
    for mode in ("probe", "continuous", "once"):
        w.toggle_mic(mode)
        w.voice.start.assert_not_called()
        assert "профиль" in w.error.call_args.args[0]
    w.toggle_mic("enroll")
    w.voice.start.assert_called_once_with("enroll")
    assert w.profile.path.read_bytes() == b"damaged"


def test_discard_voice_samples_keeps_existing_profile(qtbot, tmp_path):
    import numpy as np

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.profile.path.write_bytes(b"previous")
    x = np.full(68000, 0.15, dtype="f")
    r = dict(spk=np.ones(256), spk_frames=319)
    for n in [1, 2]:
        assert w.profile.enroll(x, r) == n
        w.event_received("enroll", n)
    w.event_received("mic", "enroll")
    assert not w.discard_button.isEnabled() and not w.remove_profile_button.isEnabled()
    w.event_received("mic", "off")
    assert not w.discard_button.isHidden()
    w.discard_button.click()
    assert w.discard_button.isHidden() and not w.profile.samples
    assert "не изменён" in w.sample_info.text()
    assert w.profile.path.read_bytes() == b"previous"
