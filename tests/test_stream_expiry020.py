"""Deliver only current microphone requests, even if Qt handles them late."""

import sys
from threading import Event
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest
from PySide6.QtWidgets import QMessageBox

from aki.audio_status import InputError, Issue
from aki.command_speech import Proposal
from aki.speech.capture import Ring
from aki.speech.endpoint import Segment
from aki.speech.pipeline import SegmentPump
from aki.storage import Store
from aki.ui import Window
from aki.voice_log import phrase_rows

BLOCK = (np.full((512, 1), 0.1, "f"), False)


@pytest.fixture
def recording(qtbot, tmp_path, monkeypatch):
    driver = MagicMock()
    driver.query_devices.return_value = {"default_samplerate": 16000}
    stream = driver.InputStream.return_value.__enter__.return_value
    stream.read_available = 0
    stream.read.return_value = BLOCK
    detector = MagicMock()
    detector.empty.return_value = False
    detector.front.samples = np.full(16000, 0.1, "f")
    monkeypatch.setitem(sys.modules, "sounddevice", driver)
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setattr("aki.voice.vad", lambda _: detector)
    db = Store(tmp_path)
    db.set("speak", False)
    db.set("verify", False)
    db.set("voice_log", True)
    window = Window(db, boot=False)
    qtbot.addWidget(window)
    sent = []
    window.submit = lambda text, source: sent.append((text, source))
    window.voice.recognize = lambda *_: {
        "text": "аки который час",
        "backend": "giga",
        "signal_ok": True,
    }
    yield window, stream, sent
    window.dismiss_offer()
    window.close()
    db.close()


@pytest.mark.parametrize("action", ["stop", "mute", "shortcut"])
def test_stop_between_decoder_and_window_revokes_result(recording, qapp, action):
    window, stream, sent = recording
    voice = window.voice

    def deliver(*args):
        # The capture worker checked its epoch, then Qt cancelled the request
        # before the worker could enter the window's authorization callback.
        if action == "mute":
            window.hard_mute()
        elif action == "shortcut":
            window.hotkey()
        else:
            voice.stop()
        return window.heard(*args)

    voice.heard = deliver
    stream.read.side_effect = [BLOCK, OSError("device disconnected")]
    voice.listen("continuous" if action == "shortcut" else "once")
    qapp.processEvents()
    assert sent == []
    assert not phrase_rows(window.db)


def test_windows_reports_unplug_before_driver_error(recording, qapp, monkeypatch):
    window, stream, sent = recording
    voice = window.voice
    epoch = voice.epoch
    window.audio_stamp = (False, 1, 1)
    monkeypatch.setattr("aki.audio_status.system_snapshot", lambda: (False, 0, 1))
    voice.recognize = Mock(wraps=voice.recognize)

    def read(_):
        if stream.read.call_count == 1:
            return BLOCK
        if stream.read.call_count == 2:
            # Windows knows the device has gone, but the old driver still
            # returns buffered samples. Qt has yet to dispatch the first one.
            window.check_audio_changes()
            qapp.processEvents()
            return BLOCK
        raise OSError("device disconnected")

    stream.read.side_effect = read
    assert voice.listen("continuous")
    qapp.processEvents()
    assert window.input_issue == Issue.MISSING
    assert not sent
    assert voice.recognize.call_count == 1
    assert not voice.cancel.is_set() and voice.epoch == epoch


@pytest.mark.parametrize(
    "wake",
    [
        {"text": "аки"},
        {"text": "", "acoustic_wake": True},
        {"text": "", "acoustic_wake": True, "only_wake": True},
    ],
)
def test_wake_expires_during_authorization(recording, monkeypatch, wake):
    window, _, sent = recording
    now = 100
    monkeypatch.setattr("aki.ui.time", Mock(monotonic=lambda: now))
    original = window.profile.wake_text

    def slow_wake(result):
        nonlocal now
        now = 101
        return original(result)

    monkeypatch.setattr(window.profile, "wake_text", slow_wake)
    result = dict(window.voice.recognize(), **wake, request_deadline=101)
    assert window.heard("continuous", None, result) is not True
    assert window.last_voice_step == "ASR_TIMEOUT"
    assert "confirm_next" not in result
    assert not sent


@pytest.mark.parametrize(
    "error,issue,retry",
    [
        (OSError("device disconnected"), Issue.MISSING, True),
        (OSError("exclusive use"), Issue.UNAVAILABLE, True),
        (PermissionError("access denied"), Issue.DENIED, False),
    ],
)
def test_device_error_revokes_queued_delivery(recording, qapp, error, issue, retry):
    window, stream, sent = recording
    voice = window.voice
    stream.read.side_effect = [BLOCK, error]
    # Window.bus.post is queued. Deliver all pending callbacks after the error.
    assert bool(voice.listen("continuous")) is retry
    qapp.processEvents()
    assert window.input_issue == issue
    assert sent == []
    if retry:
        # Reconnecting does not require a new manual grant. The stale
        # request must not make a fresh named request look like a duplicate.
        def reconnect(_):
            if stream.read.call_count == 3:
                return BLOCK
            qapp.processEvents()
            raise OSError("device disconnected")

        stream.read.side_effect = reconnect
        voice.listen("continuous")
        assert sent == [("который час", "voice")]


@pytest.mark.parametrize("action", ["stop", "mute", "turn", "expired"])
def test_cancelled_delivery_does_not_shadow_new_wake(
    recording, monkeypatch, qapp, action
):
    window, _, sent = recording
    voice = window.voice
    now = 100
    monkeypatch.setattr("aki.ui.time", Mock(monotonic=lambda: now))
    window.heard("continuous", None, dict(voice.recognize(), request_deadline=101))
    if action == "stop":
        voice.stop()
    elif action == "mute":
        voice.mute()
        monkeypatch.setattr(voice, "run_capture", lambda _: None)
        voice.start("continuous")
        voice.capture.join(2)
    elif action == "turn":
        window.busy = True
        window.stop_work()
    else:
        now = 101
    qapp.processEvents()
    assert sent == []
    window.heard("continuous", None, voice.recognize())
    window.heard("continuous", None, voice.recognize())
    qapp.processEvents()
    assert sent == [("который час", "voice")]
    window.heard("continuous", None, voice.recognize())
    qapp.processEvents()
    assert sent == [("который час", "voice")]


@pytest.mark.parametrize("speaker", ["owner", "other", "short", "disabled"])
def test_late_dialog_result_still_requires_owner(recording, monkeypatch, qapp, speaker):
    window, stream, sent = recording
    window.db.set("verify", speaker != "disabled")
    vectors = np.eye(256, dtype="f")
    window.profile.load = lambda: vectors[0]
    now = 100
    clock = Mock(monotonic=lambda: now)
    monkeypatch.setattr("aki.ui.time", clock)
    monkeypatch.setattr("aki.voice.time", clock)
    window.voice.invite(3)
    now += 2

    def decode(*_):
        nonlocal now
        now += 2
        return {
            "backend": "giga",
            "signal_ok": True,
            "text": "который час",
            "spk": vectors[1 if speaker == "other" else 0],
            "spk_frames": 20 if speaker == "short" else 130,
        }

    def read(_):
        if stream.read.call_count == 1:
            return BLOCK
        qapp.processEvents()
        raise OSError("device disconnected")

    stream.read.side_effect = read
    window.voice.recognize = decode
    window.voice.listen("continuous")
    assert sent == ([("который час", "voice")] if speaker == "owner" else [])
    assert bool(phrase_rows(window.db)) == (speaker == "owner")


def test_stream_loss_during_decode_blocks_authorization(recording, monkeypatch, qapp):
    window, _, sent = recording
    detector = MagicMock()
    detector.ring = Ring(2)
    detector.empty.return_value = False
    detector.front = Segment(BLOCK[0][:, 0], 0, 512, 0, False)
    monkeypatch.setattr("aki.voice.vad", lambda *args, **kwargs: detector)
    monkeypatch.setattr("aki.speech.endpoint.Endpoint", lambda *_: detector)
    decoding, disconnected = Event(), Event()
    publish = SegmentPump._send

    def receive(pump, item):
        publish(pump, item)
        if isinstance(item, InputError):
            disconnected.set()

    def read(capture, _):
        if not detector.accept_waveform.called:
            return BLOCK
        assert decoding.wait(3)
        if detector.accept_waveform.call_count == 1:
            # One more complete phrase is already waiting when the driver
            # disconnects. It must not delay reconnect by another decoding.
            return BLOCK
        raise OSError("device disconnected")

    decoded = []

    def decode(*args, **kwargs):
        decoded.append(len(args[0]))
        decoding.set()
        assert disconnected.wait(3)
        return {"text": "аки который час", "backend": "giga", "signal_ok": True}

    monkeypatch.setattr("aki.voice.Capture.read", read)
    monkeypatch.setattr(SegmentPump, "_send", receive)
    window.voice.recognize = decode
    assert window.voice.listen("continuous", buffered=True)
    qapp.processEvents()
    assert decoding.is_set() and disconnected.is_set()
    assert decoded == [512]
    assert window.input_issue == Issue.MISSING
    assert not phrase_rows(window.db)
    assert sent == []


@pytest.mark.parametrize("elapsed", [19, 20, 21])
def test_offer_has_absolute_deadline_even_when_qt_timer_is_late(
    recording, monkeypatch, elapsed
):
    window, _, sent = recording
    now = 100
    monkeypatch.setattr("aki.ui.time", Mock(monotonic=lambda: now))
    window.offer_command(Proposal("который час", "time"), lambda: True, acoustic=True)
    now += elapsed
    window.voice_offer.button(QMessageBox.Yes).click()
    assert sent == ([("который час", "voice")] if elapsed == 19 else [])
