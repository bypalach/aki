"""Removal is an explicit, local-only operation on one catalogue entry."""

import hashlib
import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QFile, Qt, QTimer
from PySide6.QtWidgets import QApplication, QBoxLayout

from aki import model_removal as removal
from aki.art import STYLE
from aki.asr_manifest import FILES
from aki.model_ui import RemoveModelDialog
from aki.models import CAT, GIGA, SPEECH_PACK, _lock, valid
from aki.storage import Store
from aki.ui import Window

QWEN = "Qwen3 1.7B"
RU = "Речь RU"
TTS = "Silero TTS"
DATA = b"GGUF" + bytes(range(120))


def payload(key):
    return DATA + (b"Qwen" if key == QWEN else b"")


@pytest.fixture
def win(tmp_path, monkeypatch, qtbot, qapp):
    # No ordinary test can call the system trash or fetch a model.
    monkeypatch.setattr(removal, "recycle", Mock(side_effect=AssertionError("trash")))
    monkeypatch.setattr(
        "aki.models.requests.get", Mock(side_effect=AssertionError("network"))
    )
    monkeypatch.setattr("aki.ui.bundled", lambda _: None)
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(STYLE)
    for key in CAT:
        name = CAT[key].file
        if name in FILES:
            members = {
                k: (len(DATA), hashlib.sha256(DATA).hexdigest()) for k in FILES[name]
            }
            monkeypatch.setitem(FILES, name, members)
        else:
            monkeypatch.setitem(
                CAT,
                key,
                replace(
                    CAT[key],
                    size=len(payload(key)),
                    sha=hashlib.sha256(payload(key)).hexdigest(),
                ),
            )
    with closing(Store(tmp_path)) as db:
        db.set("llm", QWEN)
        db.set("transcriber", GIGA)
        db.set("command_giga", True)
        db.set("speak", True)
        db.set("verify", True)
        with closing(Window(db, boot=False)) as w:
            qtbot.addWidget(w)
            w.voice.builtin = None
            w.voice.root.mkdir(exist_ok=True)
            w.profile.path.write_bytes(b"private profile")
            w.show()
            w.navigate(9)
            w.finish_transitions()
            qapp.processEvents()
            yield w
            w.hide()


def install(w, key):
    path = w.voice.root / CAT[key].file
    for name in FILES.get(path.name, (".",)):
        member = path / name
        member.parent.mkdir(exist_ok=True, parents=True)
        member.write_bytes(payload(key))
    assert valid(w.voice.root, key, full=True)
    w.models_ready()
    return path


def click(w, key, qtbot, action, before=None):
    clicked = []

    def respond():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, RemoveModelDialog)
        try:
            assert key in dialog.title.text()
            assert dialog.location.toolTip() == str(w.voice.root / CAT[key].file)
            assert dialog.cancel.isDefault() and not dialog.apply.isDefault()
            assert not dialog.permanent.isChecked()
            assert dialog.apply.text() == "В корзину"
            clicked.append(dialog.info.text())
            if before:
                before()
            if action == "enter":
                qtbot.keyClick(dialog, Qt.Key_Return)
            elif action == "cancel":
                qtbot.keyClick(dialog, Qt.Key_Escape)
            else:
                if action == "permanent":
                    qtbot.mouseClick(dialog.permanent, Qt.LeftButton)
                    assert dialog.apply.text() == "Удалить навсегда"
                qtbot.mouseClick(dialog.apply, Qt.LeftButton)
        finally:
            if dialog.isVisible():
                dialog.reject()

    button = w.remove_buttons[key]
    assert (
        not button.isHidden() and button.isEnabled() and key in button.accessibleName()
    )
    w.stack.widget(9).ensureWidgetVisible(button)
    QTimer.singleShot(0, respond)
    qtbot.mouseClick(button, Qt.LeftButton)
    assert len(clicked) == 1
    qtbot.waitUntil(lambda: w.removing_model is None)
    return clicked[0]


def test_qwen_default_cancel_and_recycle(win, qtbot, monkeypatch):
    w = win
    path = install(w, QWEN)
    source = w.db.root / "оригинал.gguf"
    source.write_bytes(payload(QWEN))
    other = install(w, "Qwen3 4B")
    recovery = path.with_suffix(".gguf.damaged-123")
    recovery.write_bytes(b"saved")
    w.engine.ai.key = (QWEN, "test")
    worker = w.engine.ai.model = Mock()
    for action in ("cancel", "enter"):
        click(w, QWEN, qtbot, action)
        worker.close.assert_not_called()
        removal.recycle.assert_not_called()
        assert path.read_bytes() == payload(QWEN) and w.db.get("llm") == QWEN
    moved = w.db.root / "moved"
    monkeypatch.setattr(removal, "recycle", lambda p: p.rename(moved))
    assert "отключится" in click(w, QWEN, qtbot, "trash")
    assert not path.exists() and moved.read_bytes() == payload(QWEN)
    assert other.read_bytes() == DATA and source.read_bytes() == payload(QWEN)
    assert recovery.read_bytes() == b"saved"
    worker.close.assert_called_once()
    assert w.engine.ai.model is None
    assert w.llm_choice.currentText() == w.db.get("llm") == "Отключена"
    assert w.remove_buttons[QWEN].isHidden()
    assert w.model_buttons[QWEN].text() == "Скачать"
    assert "в корзину" in w.model_status.text()
    assert w.db.rows("diagnostic")[0][1] == "MODEL_REMOVED"
    w.download((), gguf=source)
    qtbot.waitUntil(lambda: not w.downloading)
    assert path.read_bytes() == payload(QWEN) and not w.remove_buttons[QWEN].isHidden()
    assert w.db.get("llm") == "Отключена" and not w.use_model.isHidden()
    w.use_model.click()
    assert w.db.get("llm") == QWEN


def test_remove_other_model_preserves_running_chat_and_selection(win, qtbot):
    key = "Qwen3 8B"
    path = install(win, key)
    win.engine.ai.key = (QWEN,)
    worker = win.engine.ai.model = Mock()
    win.use_model.setProperty("verified", key)
    win.use_model.show()
    click(win, key, qtbot, "permanent")
    assert not path.exists() and "навсегда" in win.model_status.text()
    removal.recycle.assert_not_called()
    assert win.db.get("llm") == QWEN and win.engine.ai.model is worker
    worker.close.assert_not_called()
    assert win.use_model.isHidden() and not win.use_model.property("verified")


@pytest.mark.parametrize(
    "key",
    [
        RU,
        "Диктор",
        "Диктор Vosk",
        "Silero VAD",
        GIGA,
        TTS,
        "Проектор VL",
        "Qwen2.5-VL 7B",
    ],
)
def test_permanent_only_affects_chosen_copy(win, key, qtbot):
    w = win
    w.ru_checked = True
    paths = {
        k: install(w, k)
        for k in (*SPEECH_PACK, "Диктор Vosk", GIGA, "Проектор VL", "Qwen2.5-VL 7B")
    }
    assert not w.voice_next.isHidden()
    zip_path = paths[RU].with_suffix(".zip")
    zip_path.write_bytes(b"original")
    w.voice.rec.model = w.voice.rec.spk = w.voice.rec.extractor = object()
    w.voice.synth = w.transcripts.rec.model = object()
    click(w, key, qtbot, "permanent")
    for k, path in paths.items():
        assert path.exists() is (k != key)
    assert zip_path.read_bytes() == b"original"
    assert w.profile.path.read_bytes() == b"private profile" and w.db.get("verify")
    assert w.voice_next.isHidden() is (key in SPEECH_PACK)
    assert w.ru_checked is (key != RU)
    assert (w.voice.rec.model is None) is (key == RU)
    assert (w.voice.rec.spk is None) is (key == "Диктор Vosk")
    assert (w.voice.rec.extractor is None) is (key == "Диктор")
    assert (w.transcripts.rec.model is None) is (key == GIGA)
    assert w.db.get("command_giga") is (key != GIGA)
    assert w.db.get("transcriber") == ("Vosk" if key == GIGA else GIGA)
    assert (w.voice.synth is None) is (key == TTS)
    assert w.db.get("speak") is (key != TTS)
    assert w.db.get("llm") == QWEN


def test_bundled_voice_cannot_be_removed_even_after_import(win, qtbot):
    w = win
    builtin = w.db.root / "offline" / CAT[TTS].file
    builtin.parent.mkdir()
    builtin.write_bytes(DATA)
    w.voice.builtin = builtin
    w.models_ready()
    assert w.remove_buttons[TTS].isHidden() and w.voice.has_builtin(full=True)
    assert "Встроенный" in w.model_rows[TTS].details.text()
    extra = install(w, TTS)
    assert "Встроенный голос" in click(w, TTS, qtbot, "permanent")
    assert not extra.exists() and w.remove_buttons[TTS].isHidden()
    assert builtin.read_bytes() == DATA and w.db.get("speak")
    assert w.model_buttons[TTS].text() == "Проверить"
    w.voice.builtin = install(w, TTS)
    w.models_ready()
    assert w.remove_buttons[TTS].isHidden()
    with pytest.raises(ValueError, match="Встроенный"):
        removal.inspect_copy(w.voice.root, TTS, w.voice.builtin)


def test_refuses_unrecognized_files_but_allows_damaged_pack(win, qtbot):
    pack = install(win, RU)
    extra = pack / "личный.txt"
    extra.write_bytes(b"keep")
    win.remove_model(RU)
    assert extra.read_bytes() == b"keep" and "посторонние" in win.notice.text()
    extra.rename(win.db.root / extra.name)
    (pack / "am/final.mdl").unlink()
    win.needs_repair.add(RU)
    win.retry_offer((RU,))
    win.models_ready()
    click(win, RU, qtbot, "permanent")
    assert not pack.exists() and RU not in win.needs_repair
    assert win.retry_request is None and win.retry_button.isHidden()


def test_refuses_unknown_or_linked_destinations(win):
    destination = install(win, RU)
    file = destination / "am/final.mdl"
    backup = win.db.root / "другой файл"
    file.rename(backup)
    with pytest.raises(ValueError):
        removal.inspect_copy(win.voice.root, "../etc")
    with pytest.raises(ValueError):
        removal.inspect_copy(win.db.root, RU)
    try:
        file.symlink_to(backup)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError, match="ссылки"):
        removal.inspect_copy(win.voice.root, RU)
    file.unlink()
    linked = win.voice.root / CAT[QWEN].file
    linked.symlink_to(backup)
    with pytest.raises(ValueError):
        removal.inspect_copy(win.voice.root, QWEN)
    assert backup.read_bytes() == DATA


@pytest.mark.parametrize("stage", ["dialog", "unload"])
def test_replacement_must_be_confirmed_again(win, qtbot, stage):
    path = install(win, QWEN)

    def swap():
        path.rename(win.db.root / "backup")
        path.write_bytes(b"changed")

    win.engine.ai.key = (QWEN,)
    worker = win.engine.ai.model = Mock()
    if stage == "unload":
        worker.close.side_effect = swap
    click(win, QWEN, qtbot, "permanent", swap if stage == "dialog" else None)
    assert path.read_bytes() == b"changed"
    assert win.db.get("llm") == QWEN and "изменилось" in win.notice.text()


@pytest.mark.parametrize("response", [False, (False, "")])
def test_no_permanent_fallback_when_trash_unavailable(
    win, qtbot, monkeypatch, response
):
    path = install(win, QWEN)
    monkeypatch.setattr(QFile, "moveToTrash", staticmethod(lambda _: response))
    monkeypatch.setattr(removal, "recycle", real_recycle)
    click(win, QWEN, qtbot, "trash")
    assert "доступна ли корзина" in win.notice.text()
    assert path.read_bytes() == payload(QWEN) and win.db.get("llm") == QWEN
    assert win.db.rows("diagnostic")[0][1] == "MODEL_REMOVE_FAIL"


real_recycle = removal.recycle


@pytest.mark.parametrize("response", [True, (True, "in-trash")])
def test_qt_recycling_result_is_applied_once(tmp_path, response, monkeypatch):
    move = Mock(return_value=response)
    monkeypatch.setattr(QFile, "moveToTrash", staticmethod(move))
    path = tmp_path / "temporary.gguf"
    real_recycle(path)
    move.assert_called_once_with(str(path))


def test_active_capture_transcript_transfer_and_locked_files(win, qtbot):
    path = install(win, RU)
    win.event_received("mic", "continuous")
    win.remove_model(RU)
    assert "остановите микрофон" in win.notice.text()
    win.event_received("mic", "off")
    win.transcripts.cancel = Event()
    win.remove_model(RU)
    assert "расшифровку" in win.notice.text()
    win.transcripts.cancel = None
    win.downloading = True
    win.remove_model(RU)
    assert "операции с моделями" in win.notice.text()
    win.downloading = False
    for lock in (_lock, win.mobile.voice_slot, win.voice.rec.guard):
        with lock:
            click(win, RU, qtbot, "permanent")
            assert "используется" in win.notice.text()
            assert win.remove_buttons[RU].isEnabled()
    assert path.exists() and win.db.get("verify")


def test_no_second_transfer_during_removal(win, qtbot, monkeypatch):
    install(win, RU)
    queued = []
    monkeypatch.setattr(
        win, "job", lambda fn, done, failed: queued.append((fn, done, failed))
    )

    def respond():
        QApplication.activeModalWidget().apply.click()

    QTimer.singleShot(0, respond)
    win.remove_buttons[RU].click()
    assert win.removing_model == RU and not win.pack_button.isEnabled()
    assert all(not b.isEnabled() for b in win.remove_buttons.values())
    assert not win.choose_models_button.isEnabled()
    win.download(QWEN)
    win.toggle_mic("once")
    assert "удаления" in win.notice.text() and not win.transcripts.ready()
    assert len(queued) == 1 and not win.downloading
    queued[0][2]("Файл занят.")
    assert not win.removing_model and win.pack_button.isEnabled()


@pytest.mark.parametrize("width,height", [(740, 470), (1020, 760), (1280, 800)])
def test_models_fit_window(width, height, win, qapp):
    for key in CAT:
        install(win, key)
    win.resize(width, height)
    qapp.processEvents()
    assert (
        win.width() == width
        and win.stack.widget(9).horizontalScrollBar().maximum() == 0
    )
    if width == 1020:
        assert win.model_actions.direction() == QBoxLayout.TopToBottom
    for item in win.model_rows.values():
        assert item.remove.isVisible() and not item.remove.icon().isNull()
        assert item.remove.geometry().right() < item.width()
        assert item.title.width() > 0


def test_folders_on_python_311_windows_and_volume_mounts(win, monkeypatch):
    folder = install(win, RU)

    def unsupported(*args):
        raise NotImplementedError("Path.is_mount is unavailable on Windows 3.11")

    monkeypatch.setattr(Path, "is_mount", unsupported)
    assert removal.inspect_copy(win.voice.root, RU).path == folder
    monkeypatch.setattr(os.path, "ismount", lambda path: path == folder / "am")
    with pytest.raises(ValueError, match="ссылки"):
        removal.inspect_copy(win.voice.root, RU)
