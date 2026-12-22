"""Real Qt hits and persistence, without OS shortcuts or actual capture."""

import os
from contextlib import closing
from threading import Event
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox

from aki.art import STYLE
from aki.storage import Store
from aki.ui import Window


def tap(box, qtbot, x):
    qtbot.mouseClick(box, Qt.LeftButton, pos=QPoint(x, box.height() // 2))


def test_whole_preference_row_keyboard_and_restart(tmp_path, qtbot, qapp, monkeypatch):
    monkeypatch.setattr("aki.control.autostart", Mock())
    monkeypatch.setattr(Window, "setup_hotkeys", Mock())
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(STYLE)
    expected = {}
    with closing(Store(tmp_path)) as db, closing(Window(db, boot=False)) as w:
        qtbot.addWidget(w)
        w.show()
        for i in (1, 6, 10, 11):
            w.navigate(i)
            w.finish_transitions()
            qapp.processEvents()
            page = w.stack.widget(i)
            for box in page.findChildren(QCheckBox):
                key = box.property("setting")
                assert key and key not in expected
                if not box.isEnabled():
                    assert os.name != "nt" and key in {"autorun", "keep_dialog"}
                    continue
                if hasattr(page, "ensureWidgetVisible"):
                    page.ensureWidgetVisible(box)
                    qapp.processEvents()
                initial = box.isChecked()
                for x in (12, box.width() // 2, box.width() - 8):
                    tap(box, qtbot, x)
                    assert box.isChecked() != initial, key
                    assert db.get(key) is (initial if key == "verify" else not initial)
                    tap(box, qtbot, x)
                    assert box.isChecked() == initial, key
                box.setFocus()
                qtbot.keyClick(box, Qt.Key_Space)
                expected[key] = not initial
                assert box.isChecked() == expected[key]
        assert {
            "speak",
            "verify",
            "listen_start",
            "command_giga",
            "anim",
            "quiet",
        } <= expected.keys()
        w.hide()
    with closing(Store(tmp_path)) as db, closing(Window(db, boot=False)) as restored:
        qtbot.addWidget(restored)
        for box in restored.findChildren(QCheckBox):
            key = box.property("setting")
            if key in expected:
                assert box.isChecked() == expected.pop(key), key
        assert not expected


@pytest.mark.parametrize("option_key", ["any_voice", "free_voice", "command_giga"])
@pytest.mark.parametrize("initial", [False, True])
def test_active_voice_switch_waits_for_capture_to_end(
    tmp_path, qtbot, initial, option_key
):
    with closing(Store(tmp_path)) as db, closing(Window(db, boot=False)) as w:
        qtbot.addWidget(w)
        w.show()
        w.navigate(6)
        w.finish_transitions()
        w.profile.path.write_bytes(b"fixture")
        option = getattr(w, option_key)
        option.setChecked(initial)
        key = option.property("setting")
        previous = db.get(key, key == "verify")
        w.event_received("mic", "continuous")
        assert option.isEnabled() and not w.voice_lock_hint.isHidden()

        def choose(ok):
            dialog = QApplication.activeModalWidget()
            assert isinstance(dialog, QMessageBox)
            assert dialog.defaultButton().text() == "Отмена"
            assert option.text() in dialog.text()
            if ok:
                next(
                    b for b in dialog.buttons() if b.text().startswith("Остановить")
                ).click()
            else:
                dialog.reject()

        QTimer.singleShot(0, lambda: choose(False))
        tap(option, qtbot, option.width() - 10)
        assert not w.voice.cancel.is_set() and option.isChecked() is initial
        assert db.get(key, key == "verify") is previous
        QTimer.singleShot(0, lambda: choose(True))
        tap(option, qtbot, 10)
        assert w.voice.cancel.is_set() and db.get("hard_mute")
        assert (
            option.isChecked() is initial and db.get(key, key == "verify") is previous
        )
        w.event_received("mic", "off")
        assert option.isChecked() is not initial and db.get(key) is not previous
        assert w.voice_lock_hint.isHidden() and w.pending_voice_preference is None
        assert w.profile.path.read_bytes() == b"fixture"
        w.hide()


def test_voice_switch_discards_a_stale_change(tmp_path, monkeypatch, qtbot):
    with closing(Store(tmp_path)) as db, closing(Window(db, boot=False)) as w:
        qtbot.addWidget(w)
        monkeypatch.setattr(w, "confirm_voice_change", lambda *_: True)
        w.event_received("mic", "continuous")
        w.any_voice.click()
        w.voice.cancel = Event()
        w.event_received("mic", "off")
        assert not w.any_voice.isChecked() and db.get("verify", True)
        assert w.pending_voice_preference is None
