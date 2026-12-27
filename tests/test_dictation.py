"""Speech data can become editable text, never an automatic system action."""

import os
import threading
import wave
from unittest.mock import Mock

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog

from aki.dictation import Dictation
from aki.models import GIGA
from aki.storage import Store
from aki.transcript_ui import Draft, save_document
from aki.ui import Window


def audio(path, samples, rate=16000, channels=1, width=2):
    with wave.open(str(path), "wb") as f:
        f.setparams((channels, width, rate, 0, "NONE", "not compressed"))
        f.writeframes(samples.tobytes())
    return path


def test_windows_cut_on_pauses_include_every_frame(tmp_path, monkeypatch):
    rate = 8000
    samples = np.full((rate * 65 + 23, 2), 500, dtype="<i2")
    samples[:, 1] = 700
    samples[rate * 22 : rate * 22 + rate // 2, :] = 0
    samples[rate * 44 : rate * 44 + rate // 2, :] = 0
    path = audio(tmp_path / "Запись.wav", samples, rate, 2)
    chunks = []
    updates = []
    recognizer = Dictation(tmp_path)

    def fake(x, sr, cancel):
        assert sr == rate
        chunks.append(x)
        return str(len(chunks))

    monkeypatch.setattr(recognizer, "text", fake)
    assert (
        recognizer.transcribe(path, progress=lambda n, t: updates.append(n / t))
        == "1 2 3"
    )
    assert 22 * rate < len(chunks[0]) < 23 * rate
    assert 44 * rate < sum(map(len, chunks[:2])) < 45 * rate
    np.testing.assert_allclose(np.concatenate(chunks), samples.mean(axis=1) / 32768)
    assert updates == sorted(updates) and updates[-1] == 1


@pytest.mark.parametrize(
    "rate,width,channels", [(4000, 2, 1), (192000, 2, 1), (16000, 1, 1), (16000, 2, 3)]
)
def test_audio_validation_happens_before_model_load(tmp_path, rate, width, channels):
    rec = Dictation(tmp_path)
    path = audio(
        tmp_path / "file.wav", np.ones(360, dtype="<i2"), rate, channels, width
    )
    with pytest.raises(ValueError, match="Частота|PCM16"):
        rec.transcribe(path)
    assert rec.model is None


def test_interrupted_file_and_truncated_wav(tmp_path, monkeypatch):
    rec = Dictation(tmp_path)
    mock = Mock(return_value="данные")
    monkeypatch.setattr(rec, "text", mock)
    stop = threading.Event()
    path = audio(tmp_path / "long.wav", np.ones(16000 * 43, dtype="<i2"))
    with pytest.raises(InterruptedError):
        rec.transcribe(path, cancel=stop, progress=lambda *_: stop.set())
    assert mock.call_count == 1
    path.write_bytes(path.read_bytes()[:-400])
    with pytest.raises(ValueError, match="обрывается"):
        rec.transcribe(path)


def test_no_automatic_download_on_missing_files(tmp_path):
    rec = Dictation(tmp_path)
    assert rec.text(np.zeros(80, dtype="f")) == ""
    with pytest.raises(ValueError, match="GigaAM"):
        rec.text(np.ones(8000, dtype="f"))
    assert rec.model is None
    assert not any(tmp_path.iterdir())


def test_save_refuses_overwrite_and_paths(tmp_path):
    path = save_document(tmp_path, "Встреча.txt", "слово")
    for name in ["../вне", r"..\вне", "CON", "Встреча", "Встреча.txt", " "]:
        with pytest.raises(ValueError):
            save_document(tmp_path, name, "новый текст")
    assert path.read_text(encoding="utf-8") == "слово"


@pytest.fixture
def window(qtbot, tmp_path, qapp):
    from aki.art import STYLE

    qapp.setStyle("Fusion")
    qapp.setStyleSheet(STYLE)
    w = Window(Store(tmp_path / "тест"), boot=False)
    qtbot.addWidget(w)
    w.engine.desktop = Mock()
    w.show()
    w.navigate(1)
    return w


def test_manual_draft_is_not_routed_or_saved(qtbot, window, monkeypatch):
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    w = window
    w.entry.setText("До этого")
    w.db.set("verify", False)
    monkeypatch.setattr("aki.ui.valid", lambda *_: True)
    w.voice.start = Mock()
    w.transcripts.mic_button.click()
    w.voice.start.assert_called_once_with("draft")
    w.heard("draft", None, {"text": "выключи компьютер"})
    w.event_received("mic", "off")
    qtbot.waitUntil(lambda: w.findChild(Draft) is not None)
    d = w.findChild(Draft)
    assert d.editor.toPlainText() == "выключи компьютер"
    assert not w.dialog.toPlainText() and not w.db.rows("event")
    assert not w.engine.desktop.mock_calls and not w.engine.chat.snapshot()[1]
    assert not list((w.db.root / "Documents").iterdir())
    d.editor.setPlainText("Открой YouTube и поставь таймер на час")
    qtbot.keyClick(d.editor, Qt.Key_Return)
    assert d.isVisible() and w.entry.text() == "До этого"
    d.to_entry.click()
    assert w.entry.text() == "До этого Открой YouTube и поставь таймер на час"
    assert not w.engine.desktop.mock_calls and not w.db.rows("alarm")


def test_owner_check_precedes_neural_draft(qtbot, window, monkeypatch):
    w = window
    w.db.set("transcriber", GIGA)
    verify = Mock(side_effect=ValueError("Голос не подтверждён."))
    monkeypatch.setattr(w.profile, "verify_speaker", verify)
    text = Mock(return_value="Не показывать")
    monkeypatch.setattr(w.transcripts.rec, "text", text)
    w.heard("draft", np.ones(16000, dtype="f"), {"text": "таймер на час"})
    qtbot.waitUntil(lambda: "не подтверждён" in w.notice.text())
    verify.assert_called_once()
    text.assert_not_called()
    assert not w.findChild(Draft) and not w.db.rows("alarm")


def test_giga_mic_uses_verified_audio_not_wake_rule(qtbot, window, monkeypatch):
    w = window
    w.db.set("transcriber", GIGA)
    monkeypatch.setattr("aki.transcript_ui.valid", lambda *a: True)
    monkeypatch.setattr(w.profile, "verify_speaker", Mock())
    x = np.ones(1234, dtype="f")

    def text(audio, cancel):
        assert audio is x
        return "Эй, Аки! Добавь задачу выключить свет."

    monkeypatch.setattr(w.transcripts.rec, "text", text)
    w.heard("draft", x, {"text": "эй оки"})
    qtbot.waitUntil(lambda: w.findChild(Draft) is not None)
    d = w.findChild(Draft)
    assert "задачу" in d.editor.toPlainText()
    assert not w.db.rows("task") and not w.dialog.toPlainText()
    d.reject()


def test_draft_stop_while_model_loads(qtbot, window, monkeypatch):
    w = window
    start = threading.Event()
    gate = threading.Event()

    def slow(path, *, cancel, progress):
        start.set()
        gate.wait(4)
        return "Не показывать"

    monkeypatch.setattr(w.voice.rec, "transcribe", slow)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("Тест.wav", ""))
    w.transcripts.wav.click()
    qtbot.waitUntil(start.is_set)
    assert not w.transcripts.mic_button.isEnabled()
    w.stop_work()
    gate.set()
    qtbot.waitUntil(lambda: w.transcripts.cancel is None)
    assert not w.findChild(Draft) and not w.dialog.toPlainText()
    assert w.transcripts.mic_button.isEnabled()


def test_text_area_and_save_are_plain_text(qtbot, window, monkeypatch):
    w = window
    draft = Draft(w, "<b>Ссылка</b>\nНовый абзац.", "test")
    draft.open()
    assert draft.editor.toPlainText().startswith("<b>")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Проверка", ""))
    draft.save_button.click()
    assert not (w.db.root / "Documents" / "Проверка.txt").exists()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Проверка", True))
    draft.save_button.click()
    assert (w.db.root / "Documents" / "Проверка.txt").read_text(
        encoding="utf8"
    ) == draft.editor.toPlainText()
    draft.editor.setPlainText("я" * 4200)
    draft.to_entry.click()
    assert not w.entry.text() and "фрагмент" in draft.help.text()
    draft.reject()


def test_local_archive_selects_model_only_after_click(
    qtbot, window, tmp_path, monkeypatch
):
    w = window
    path = tmp_path / "Архив.tar.bz2"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    good = Mock(side_effect=lambda root, archive, cb: cb(1, 1))
    monkeypatch.setattr("aki.ui.install_archive", good)
    monkeypatch.setattr("aki.ui.valid", lambda *a, **k: True)
    w.local_pack_button.click()
    qtbot.waitUntil(lambda: not w.downloading)
    assert good.call_args.args[:2] == (w.voice.root, path)
    assert w.transcriber_choice.currentText() == "Vosk" and not w.use_model.isHidden()
    w.use_model.click()
    assert w.db.get("transcriber") == GIGA and w.use_model.isHidden()
    assert w.engine.ai.model is None and w.transcripts.rec.model is None


def test_narrow_wav_draft_and_selection(window, qtbot, monkeypatch):
    w = window
    w.resize(740, 470)
    w.navigate(9)
    area = w.stack.currentWidget()

    def fits():
        assert area.horizontalScrollBar().maximum() == 0, (
            area.viewport().width(),
            area.widget().minimumSizeHint().width(),
            [
                item.minimumSize().width()
                for item in (w.pages[9].itemAt(i) for i in range(w.pages[9].count()))
            ],
        )

    qtbot.waitUntil(fits)
    w.navigate(1)
    w.engine.run = Mock()
    w.voice.rec.transcribe = Mock(return_value="поставь таймер на час\nвторая строка")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("Запись.wav", ""))
    w.transcripts.wav.click()
    qtbot.waitUntil(lambda: w.findChild(Draft) is not None)
    d = w.findChild(Draft)
    assert d.width() <= 740 and d.height() <= 470
    for button in (d.to_entry, d.save_button, d.correct, d.discard):
        assert button.isVisible() and d.rect().contains(
            button.mapTo(d, button.rect().center())
        )
    cursor = d.editor.textCursor()
    cursor.select(cursor.SelectionType.LineUnderCursor)
    d.editor.setTextCursor(cursor)
    d.to_entry.click()
    assert w.entry.text() == "поставь таймер на час"
    w.engine.run.assert_not_called()
    assert not w.db.rows("alarm") and not w.engine.desktop.mock_calls


def test_hotkey_cannot_replace_pending_or_visible_dictation(window, qtbot, monkeypatch):
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    w = window
    w.db.set("transcriber", GIGA)
    monkeypatch.setattr("aki.transcript_ui.valid", lambda *a: True)
    monkeypatch.setattr("aki.ui.valid", lambda *a: True)
    w.profile.path.touch()
    w.voice.speaker_model = Mock(return_value="Диктор")
    w.profile.verify_speaker = Mock()
    w.voice.start = Mock()
    w.submit = Mock()
    entered, release = threading.Event(), threading.Event()

    def recognize(x, cancel):
        entered.set()
        release.wait(5)
        return "Аки, поставь таймер на минуту."

    w.transcripts.rec.text = recognize
    w.heard("draft", np.ones(16000, dtype="f"), {})
    w.event_received("mic", "off")
    try:
        qtbot.waitUntil(entered.is_set)
        w.hotkey()
        w.voice.start.assert_not_called()
        w.mic_button.click()
        w.voice.start.assert_not_called()
    finally:
        release.set()
    qtbot.waitUntil(lambda: w.findChild(Draft) is not None)
    draft = w.findChild(Draft)
    w.hotkey()
    w.voice.start.assert_not_called()
    assert draft.isVisible()
    assert not w.dialog.toPlainText() and not w.entry.text()
    draft.reject()
    w.hotkey()
    w.voice.start.assert_called_once_with("once")
    w.submit.assert_not_called()


def test_old_command_is_dropped_when_capture_changes(window, qtbot):
    w = window
    w.profile.authorize = Mock(return_value="поставь таймер на минуту")
    w.submit = Mock()
    w.heard("once", None, {})
    w.voice.mute()
    w.voice.cancel = threading.Event()
    w.db.set("hard_mute", False)
    delivered = threading.Event()
    w.bus.post.emit(delivered.set)
    qtbot.waitUntil(delivered.is_set)
    w.submit.assert_not_called()


def test_saved_draft_stays_on_narrow_screen(window, qtbot, monkeypatch):
    w = window
    w.resize(740, 470)
    d = Draft(w, "Проверка длинного имени", "Vosk")
    d.open()
    name = "Д" * 107 + ".TXT"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: (name, True))
    d.save_button.click()
    qtbot.waitUntil(lambda: d.help.text().startswith("Сохранено"))
    assert [p.name for p in (w.db.root / "Documents").iterdir()] == [name]
    assert d.minimumSizeHint().width() <= w.width()
    assert d.help.toolTip() == str(w.db.root / "Documents" / name)
    d.reject()


@pytest.mark.parametrize("mode", ["starting", "draft"])
def test_file_picker_cannot_compete_with_live_dictation(window, monkeypatch, mode):
    w = window
    w.event_received("mic", mode)
    choose = Mock(return_value=("", ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    w.transcripts.wav.click()
    choose.assert_not_called()
    assert "завершите запись" in w.notice.text()
    w.event_received("mic", "off")
    w.transcripts.wav.click()
    choose.assert_called_once()


def test_editing_a_wav_never_opens_manual_command_window(window, qapp, qtbot):
    w = window
    w.event_received("mic", "continuous")
    d = Draft(w, "поставь таймер", "Vosk")
    d.open()
    assert qapp.activeModalWidget() == d
    w.hotkey()
    assert w.voice.manual_until == 0
    d.reject()
    qtbot.waitUntil(lambda: qapp.activeModalWidget() is None)
    w.hotkey()
    assert w.voice.manual_until > 0


def test_wide_button_metrics_do_not_expand_draft(window, qapp):
    window.resize(740, 470)
    d = Draft(window, "Уточни имя", GIGA)
    buttons = (d.to_entry, d.save_button, d.correct, d.discard)
    # The width hints from the Windows font and style exceed the Linux ones.
    for action in buttons:
        action.setMinimumWidth(185)
    d.open()
    try:
        qapp.processEvents()
        assert d.minimumSizeHint().width() <= window.width()
        assert d.width() <= window.width() and d.height() <= window.height()
        for action in buttons:
            assert action.isVisible() and not action.autoDefault()
            assert d.rect().contains(action.mapTo(d, action.rect().bottomRight()))
    finally:
        d.reject()
