"""Intentional silence, Windows privacy denial and device loss are different."""

import sys
from unittest.mock import Mock, MagicMock

import numpy as np
import pytest

from aki import audio_status
from aki.audio_status import Issue
from aki.storage import Store
from aki.ui import Window


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(audio_status, "denied", lambda: False)
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    yield w
    w.close()
    w.db.close()


@pytest.mark.parametrize(
    "error, expected",
    [
        (PermissionError("access denied"), Issue.DENIED),
        (OSError("audio device disconnected"), Issue.MISSING),
        (OSError("exclusive use"), Issue.UNAVAILABLE),
    ],
)
def test_specific_error_survives_off_until_new_capture(
    error, expected, window, monkeypatch
):
    sd = MagicMock()
    sd.query_devices.return_value = {"default_samplerate": 16000}
    sd.InputStream.side_effect = error
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    w = window
    w.error = Mock(wraps=w.error)
    w.event_received("mic", "starting")
    w.voice.listen("level")
    for _ in range(3):
        w.event_received("mic_issue", expected)
        w.event_received("mic", "off")
    w.error.assert_called_once_with(expected.hint)
    assert w.mic_caption.text() == expected.title and w.microphone == "off"
    assert expected.title in w.mic_status.text()
    if expected == Issue.DENIED:
        assert sd.InputStream.call_count == 1
    w.event_received("mic", "starting")
    w.event_received("mic", "once")
    assert w.input_issue is None and "включён" in w.mic_status.text()
    assert w.notice.isHidden()
    w.event_received("mic", "off")
    assert w.mic_caption.text() == "Микрофон выключен"


def test_no_repeated_mute_notifications(window):
    w = window
    w.error = Mock()
    w.set_state = Mock()
    w.event_received("mic", "once")
    w.event_received("mic", "off")
    w.set_state.reset_mock()
    for _ in range(6):
        w.event_received("mic", "off")
    w.set_state.assert_not_called()
    w.error.assert_not_called()
    assert w.notice.isHidden()


def test_connection_changes_do_not_start_recording(window, monkeypatch, qtbot):
    w = window
    w.voice.start = Mock()
    w.db.set("hard_mute", True)
    w.set_audio([])
    assert w.input_issue == Issue.MISSING
    stamp = [False, 0, 1]
    monkeypatch.setattr(audio_status, "system_snapshot", lambda: tuple(stamp))
    monkeypatch.setattr(audio_status, "denied", lambda: stamp[0])
    query = Mock(return_value=[(7, "USB", 1, 0)])
    monkeypatch.setattr("aki.ui.devices", query)
    w.check_audio_changes()
    stamp[1] = 1
    w.check_audio_changes()
    qtbot.waitUntil(lambda: w.input_issue is None)
    assert (
        w.mic_caption.text() == "Микрофон выключен"
        and "доступен" in w.input_info.text()
    )
    for _ in range(3):
        w.check_audio_changes()
    query.assert_called_once_with(refresh=True)
    stamp[0] = True
    w.check_audio_changes()
    qtbot.waitUntil(lambda: w.input_issue == Issue.DENIED)
    assert "запрещён" in w.mic_status.text()
    stamp[0] = False
    w.check_audio_changes()
    qtbot.waitUntil(lambda: w.input_issue is None)
    assert w.db.get("hard_mute") and w.microphone == "off"
    w.voice.start.assert_not_called()


def test_privacy_setting_stops_before_open(window, monkeypatch):
    monkeypatch.setattr("aki.voice.denied", lambda: True)
    sd = MagicMock()
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    window.event_received("mic", "starting")
    window.voice.listen("level")
    assert window.input_issue == Issue.DENIED
    sd.InputStream.assert_not_called()


def test_two_input_attempts_with_mute(window, monkeypatch, qtbot):
    sd = MagicMock()
    sd.query_devices.return_value = {"default_samplerate": 16000}
    stream = sd.InputStream.return_value.__enter__.return_value
    stream.read.return_value = (np.full((512, 1), 0.2, dtype="f"), False)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    window.hard_mute()
    for attempt in range(2):
        window.level_button.click()
        qtbot.waitUntil(
            lambda: window.microphone == "off" and not window.voice.capture.is_alive()
        )
        assert "Сигнал есть" in window.input_info.text()
        assert window.db.get("hard_mute")
        assert sd.InputStream.call_count == attempt + 1
