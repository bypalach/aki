"""Audio acquired before a keyboard request may never consume that request."""

import sys
import time
from contextlib import closing
from threading import Event
from unittest.mock import MagicMock, Mock, call

import numpy as np
import pytest

from aki.speech.capture import Capture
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
    voice.stop(manual=True)


def test_late_adc_block_cannot_consume_new_shortcut(tmp_path, monkeypatch):
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    monkeypatch.setattr("aki.speech.capture.monotonic", lambda: now)
    with closing(Store(tmp_path)) as db:
        voice = Voice(db, Mock(), Mock(), Mock())
        audio = Capture(16000, lambda: voice.epoch, voice.cancel, voice.stats)
        shortcut(voice)
        now += 0.1

        def receive(age):
            clock = Mock(currentTime=10, inputBufferAdcTime=10 - age)
            audio.callback(BLOCK[0], 512, clock, Mock(input_overflow=False))
            _, gap = audio.read(512)
            assert not gap and audio.generation == voice.epoch
            return voice._take_grant(audio.generation, audio.frame_start, audio.stamp)

        # Both callbacks run after Ctrl+Space. The first block was recorded
        # before it, and must neither be routed nor use up the invitation.
        assert receive(0.8) is None
        assert receive(0.032) == "once"
        assert receive(0.032) == "continuous"


def test_stop_while_speech_finishes_cannot_reopen_dialog(tmp_path, monkeypatch):
    entered, resume, done = Event(), Event(), Event()
    with closing(Store(tmp_path)) as db:
        db.set("speaker", "Windows")
        voice = Voice(db, Mock(), Mock(), Mock())
        monkeypatch.setattr(voice, "windows", Mock(return_value=True))
        invite = voice.invite

        def delayed_invite(*args, **kwargs):
            entered.set()
            assert resume.wait(3)
            invite(*args, **kwargs)
            done.set()

        monkeypatch.setattr(voice, "invite", delayed_invite)
        voice.speak("Проверка", conversation=30)
        try:
            assert entered.wait(3)
            assert voice.stop() is None
        finally:
            resume.set()
        assert done.wait(3)
        assert voice.dialog_until == 0
        now = time.monotonic()
        assert voice._take_grant(voice.epoch, now, now) == "continuous"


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


@pytest.mark.parametrize(
    "grant,received,decode_seconds,expected",
    [
        ("dialog", 2, 2, "dialog"),
        ("dialog", 3, 0, "continuous"),
        ("manual", 11, 2, "once"),
        ("manual", 12, 0, "continuous"),
        ("dialog", 2, 18, "ASR_TIMEOUT"),
        ("manual", 11, 18, "ASR_TIMEOUT"),
    ],
)
def test_grant_applies_to_audio_not_decoder_end(
    capture, monkeypatch, grant, received, decode_seconds, expected
):
    voice, stream, _, deliveries = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    if grant == "dialog":
        voice.invite(3)
    else:
        voice.stop()
        voice.manual_until = now + 12
    now += received
    stream.read.side_effect = [BLOCK, BLOCK, OSError("end")]

    def decode(*_):
        nonlocal now
        if voice.recognize.call_count == 1:
            now += decode_seconds
            return {"text": "который час"}
        return {"text": "открой блокнот"}

    voice.recognize = Mock(side_effect=decode)
    voice.listen("continuous")
    if expected == "ASR_TIMEOUT":
        assert call("voice_step", expected) in voice.notify.call_args_list
        assert deliveries == [("continuous", "открой блокнот")]
    else:
        assert deliveries == [
            (expected, "который час"),
            ("continuous", "открой блокнот"),
        ]


@pytest.mark.parametrize("fail", [False, True])
def test_stale_decode_cannot_clear_new_shortcut(capture, monkeypatch, fail):
    voice, stream, _, deliveries = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    stream.read.side_effect = [BLOCK, BLOCK, OSError("end")]

    def decode(*_):
        nonlocal now
        if now == 100:
            now += 19
            voice.stop()
            voice.manual_until = now + 12
            if fail:
                raise RuntimeError("old decoder failed after a new grant")
            return {"text": "фон"}
        return {"text": "который час"}

    voice.recognize = decode
    voice.listen("continuous")
    assert deliveries == [("once", "который час")]


def test_shortcut_during_timeout_notification_survives(capture, monkeypatch):
    voice, stream, _, deliveries = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    stream.read.side_effect = [BLOCK, BLOCK, OSError("end")]

    def notify(key, value):
        if value == "ASR_TIMEOUT":
            voice.stop()
            voice.manual_until = now + 12

    def decode(*_):
        nonlocal now
        if now == 100:
            now += 19
            return {"text": "фон"}
        return {"text": "который час"}

    voice.notify.side_effect = notify
    voice.recognize = decode
    voice.listen("continuous")
    assert deliveries == [("once", "который час")]


@pytest.mark.parametrize("grant", ["followup", "manual", "dialog"])
def test_interrupted_segment_consumes_only_its_grant(capture, grant):
    voice, stream, _, deliveries = capture
    if grant == "dialog":
        voice.invite(30)
    elif grant == "manual":
        shortcut(voice)
    actions = [{"text": "аки"}] if grant == "followup" else []
    actions.extend([InterruptedError(), {"text": "который час"}])
    stream.read.side_effect = [BLOCK] * len(actions) + [OSError("end")]
    voice.recognize = Mock(side_effect=actions)
    voice.listen("continuous")
    assert deliveries[-1] == ("continuous", "который час")


def test_dialog_timeout_does_not_admit_the_next_segment(capture, monkeypatch):
    voice, stream, _, deliveries = capture
    now = 100
    monkeypatch.setattr("aki.voice.time", Mock(monotonic=lambda: now))
    voice.invite(30)
    stream.read.side_effect = [BLOCK, BLOCK, OSError("end")]

    def decode(*_):
        nonlocal now
        if now == 100:
            now += 19
            return {"text": "фон"}
        return {"text": "который час"}

    voice.recognize = decode
    voice.listen("continuous")
    assert deliveries == [("continuous", "который час")]
    assert call("voice_step", "ASR_TIMEOUT") in voice.notify.call_args_list
