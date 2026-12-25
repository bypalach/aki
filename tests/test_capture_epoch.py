"""Audio acquired before a keyboard request may never consume that request."""

from contextlib import closing
import sys
import time
from unittest.mock import MagicMock, Mock, call

import numpy as np
import pytest

from aki.storage import Store
from aki.voice import Voice


@pytest.fixture
def capture(monkeypatch, tmp_path):
    device = MagicMock()
    device.query_devices.return_value = {"default_samplerate": 16000}
    stream = device.InputStream.return_value.__enter__.return_value
    stream.read_available = 0
    detector = MagicMock()
    detector.empty.return_value = False
    detector.front.samples = np.ones(16000, dtype="f")
    monkeypatch.setitem(sys.modules, "sounddevice", device)
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setattr("aki.voice.vad", lambda _: detector)
    deliveries = []

    def heard(mode, _, result):
        deliveries.append((mode, result["text"]))
        return result["text"] == "аки"

    with closing(Store(tmp_path)) as db:
        voice = Voice(db, Mock(), Mock(), heard)
        yield voice, stream, detector, deliveries
        assert voice.notify.call_args == call("mic", "off")
        assert call("voice_step", "ASR_FAIL") not in voice.notify.call_args_list


BLOCK = (np.full((512, 1), 0.1, dtype="f"), False)
OVERFLOW = (BLOCK[0], True)


def shortcut(voice):
    # Same order as Window.hotkey in continuous mode.
    voice.stop()
    voice.manual_until = time.monotonic() + 12


def test_hotkey_during_asr_drops_old_speech_and_driver_backlog(capture):
    voice, stream, detector, deliveries = capture
    stream.read.side_effect = [
        BLOCK,
        (np.zeros((1024, 1), dtype="f"), False),
        BLOCK,
        BLOCK,
        OSError("end"),
    ]
    phrases = iter(["фон", "который час", "открой блокнот"])

    def decode(*_):
        phrase = next(phrases)
        if phrase == "фон":
            stream.read_available = 1024
            shortcut(voice)
        return {"text": phrase}

    voice.recognize = decode
    voice.listen("continuous")
    assert stream.read.call_args_list[1] == call(1024)
    assert deliveries == [("once", "который час"), ("continuous", "открой блокнот")]
    detector.reset.assert_called_once()
    assert voice.manual_until == 0


def test_hotkey_during_read_resets_pending_wake(capture):
    voice, stream, detector, deliveries = capture
    blocks = iter([BLOCK, BLOCK, BLOCK, OSError("end")])

    def read(_):
        item = next(blocks)
        if stream.read.call_count == 2:
            shortcut(voice)
        if isinstance(item, Exception):
            raise item
        return item

    stream.read.side_effect = read
    voice.recognize = Mock(side_effect=[{"text": "аки"}, {"text": "время"}])
    voice.listen("continuous")
    assert deliveries == [("continuous", "аки"), ("once", "время")]
    assert call("voice_step", "EXPIRED") in voice.notify.call_args_list
    assert detector.accept_waveform.call_count == 2


@pytest.mark.parametrize("mode", ["once", "continuous"])
def test_overflow_after_wake_wait_requires_new_activation(capture, mode):
    voice, stream, detector, deliveries = capture
    stream.read.side_effect = [BLOCK, OVERFLOW, BLOCK, OSError("end")]
    voice.recognize = Mock(side_effect=[{"text": "аки"}, {"text": "время"}])
    voice.listen(mode)
    assert call("voice_step", "EXPIRED") in voice.notify.call_args_list
    assert call("voice_step", "INPUT_GAP") in voice.notify.call_args_list
    detector.reset.assert_called_once()
    if mode == "once":
        assert deliveries == [("once", "аки")]
        assert stream.read.call_count == 2
    else:
        assert deliveries == [("continuous", "аки"), ("continuous", "время")]


@pytest.mark.parametrize("mode", ["once", "continuous"])
def test_stop_during_asr_never_replays_a_command(capture, mode):
    voice, stream, _, deliveries = capture
    stream.read.side_effect = [BLOCK, OSError("end")]

    def decode(*_):
        voice.stop()
        return {"text": "аки который час"}

    voice.recognize = decode
    voice.listen(mode)
    assert not deliveries


@pytest.mark.parametrize("reason", ["expired", "stopped", "overflow"])
def test_manual_grant_cannot_be_reused(capture, reason):
    voice, stream, _, deliveries = capture
    shortcut(voice)
    if reason == "stopped":
        voice.stop()
    if reason == "expired":
        voice.manual_until = time.monotonic() - 1
    stream.read.side_effect = ([OVERFLOW] if reason == "overflow" else []) + [
        BLOCK,
        OSError("end"),
    ]
    voice.recognize = Mock(return_value={"text": "время"})
    voice.listen("continuous")
    assert deliveries == [("continuous", "время")]
    assert voice.manual_until == 0


def test_speech_interrupt_still_works(capture):
    voice, stream, _, deliveries = capture
    voice.playing.set()
    stream.read.side_effect = [BLOCK, BLOCK, OSError("end")]
    voice.recognize = Mock(return_value={"text": "аки замолчи"})
    voice.listen("continuous")
    assert deliveries == [("interrupt", "аки замолчи")]


@pytest.mark.parametrize("mode", ["once", "continuous"])
@pytest.mark.parametrize(
    ("received", "decode_seconds", "outcome"),
    [(4, 7, "followup"), (6, 0, "EXPIRED"), (7, 1, "EXPIRED"), (3, 17, "ASR_TIMEOUT")],
)
def test_followup_budget_measures_audio_separately_from_decode(
    capture, monkeypatch, mode, received, decode_seconds, outcome
):
    voice, stream, _, deliveries = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))

    def read(_):
        nonlocal now
        if stream.read.call_count == 2:
            now += received
        if stream.read.call_count > 2:
            raise OSError("end")
        return BLOCK

    def decode(*_):
        nonlocal now
        if not deliveries:
            return {"text": "аки"}
        now += decode_seconds
        return {"text": "который час"}

    stream.read.side_effect = read
    voice.recognize = Mock(side_effect=decode)
    voice.listen(mode)
    if outcome == "followup":
        assert deliveries == [(mode, "аки"), ("followup", "который час")]
    else:
        assert deliveries == [(mode, "аки")]
        assert call("voice_step", outcome) in voice.notify.call_args_list
        if outcome == "EXPIRED":
            assert voice.recognize.call_count == 1


@pytest.mark.parametrize("cancel", ["stop", "mute"])
def test_slow_followup_still_respects_stop_and_mute(capture, monkeypatch, cancel):
    voice, stream, _, deliveries = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    stream.read.side_effect = [BLOCK, BLOCK, OSError("end")]

    def decode(*_):
        nonlocal now
        if not deliveries:
            return {"text": "аки"}
        now += 7
        getattr(voice, cancel)()
        return {"text": "который час"}

    voice.recognize = decode
    voice.listen("continuous")
    assert deliveries == [("continuous", "аки")]


def test_followup_passes_original_budget_to_review(capture, monkeypatch):
    voice, stream, _, _ = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    received = []

    def hear(mode, audio, result):
        received.append((mode, result["request_deadline"]))
        return mode == "once"

    def read(_):
        nonlocal now
        now += 2
        return BLOCK

    def decode(*_):
        nonlocal now
        now += 3 if not received else 12
        return {"text": "аки" if not received else "открой настройки"}

    stream.read.side_effect = read
    voice.recognize = decode
    voice.heard = hear
    voice.listen("once")
    # First segment at t=102, invitation starts at t=105. Follow-up received
    # at t=107 and decoded by t=119, leaving only 4 seconds for a review.
    assert received == [("once", 120), ("followup", 123)]
