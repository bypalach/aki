"""The final callback can run well before ASR or the queued Qt command."""

import os
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from checks import followup_voices as follow

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def state(offset, *, end=0, pending=False, active=False):
    return SimpleNamespace(
        front=SimpleNamespace(end=end),
        empty=lambda: not end,
        ring=SimpleNamespace(offset=offset),
        pending=object() if pending else None,
        active=active,
    )


def test_wait_for_terminal_decisions_after_pcm_and_vad():
    progress = follow.Progress(64000)
    progress.frame(state(20000, end=16000))
    progress.step("ASR")
    progress.frame(state(64000, end=48000))
    assert not progress.done()
    progress.step("WAIT")
    assert not progress.done()
    progress.step("ASR")
    progress.step("VERIFIED")
    assert not progress.done()
    progress.step("SUBMIT")
    assert progress.done()


@pytest.mark.parametrize(
    "decision", ["MISMATCH", "SHORT", "ASR_EMPTY", "NO_NAME", "ASR_TIMEOUT"]
)
def test_prefix_refusal_does_not_end_the_second_request(decision):
    progress = follow.Progress(64000)
    progress.frame(state(32000, end=16000))
    progress.step("ASR")
    progress.step("NO_NAME")
    progress.frame(state(64000, pending=True))
    assert not progress.done()
    progress.frame(state(64512, active=True))
    assert not progress.done()
    progress.frame(state(65024, end=48000))
    assert not progress.done()
    progress.step("ASR")
    assert not progress.done()
    progress.step(decision)
    assert progress.done()


def test_two_independent_latency_clocks(monkeypatch):
    clock = [12.0]
    monkeypatch.setattr(follow, "monotonic", lambda: clock[0])
    progress = follow.Progress(64000)
    progress.started = 10.0
    progress.frame(state(24000, end=16000))
    progress.step("ASR")
    clock[0] += 0.5
    progress.step("WAIT")
    progress.frame(state(64000, end=48000))
    clock[0] += 1.5
    progress.step("ASR")
    clock[0] += 0.75
    progress.step("SUBMIT")
    assert progress.timings(16000, 48000, 32000) == {
        "wait_ms": 1500,
        "decision_ms": 1750,
        "asr_to_decision_ms": [500, 750],
    }


def test_missing_segment_is_not_an_instant_response():
    progress = follow.Progress(64000)
    progress.started = follow.monotonic()
    progress.frame(state(20000, end=10000))
    progress.step("ASR")
    progress.step("WAIT")
    progress.frame(state(64000))
    assert progress.done()
    assert progress.timings(10000, 48000, 32000)["decision_ms"] is None


def test_rejected_prefix_postroll_does_not_count_as_the_question():
    progress = follow.Progress(64000)
    progress.started = follow.monotonic()
    progress.frame(state(20000, end=12000))
    progress.step("ASR")
    progress.step("NO_NAME")
    progress.frame(state(64000))
    assert progress.done()
    assert progress.timings(10000, 48000, 32000)["decision_ms"] is None


def test_first_callback_already_contains_one_block(monkeypatch):
    monkeypatch.setattr(follow, "monotonic", lambda: 10.0)
    progress = follow.Progress(512)
    next(follow.blocks(np.ones(512, "f"), progress))
    assert progress.started == pytest.approx(10.0 - 512 / 16000)


def test_duplicate_terminal_decision_is_a_trial_error():
    progress = follow.Progress(512)
    progress.frame(state(512, end=512))
    progress.step("ASR")
    progress.step("WAIT")
    progress.step("NO_NAME")
    with pytest.raises(RuntimeError, match="More ASR"):
        progress.done()


def test_callback_preserves_partial_tail():
    progress = follow.Progress(515)
    blocks = follow.blocks(np.ones(515, "f"), progress)
    assert next(blocks)[0].shape == (512, 1)
    data, overflow = next(blocks)
    assert not overflow and np.count_nonzero(data) == 3
    assert data.shape == (512, 1)
    assert not next(blocks)[0].any()
    assert not progress.done()


@pytest.mark.parametrize("error", ["ASR_FAIL", "INPUT_GAP", "PACK"])
def test_capture_failure_is_not_a_negative_control(error):
    progress = follow.Progress(512)
    progress.step(error)
    with pytest.raises(RuntimeError, match=error):
        progress.done()


def test_trial_cannot_mute_between_verification_and_qt_submit(monkeypatch):
    codes = []
    app = Mock()
    w = Mock()
    w.voice.capture = None
    w.voice_step.side_effect = codes.append
    w.db.get.return_value = True
    w.engine.match.return_value = (SimpleNamespace(name="time"), None)
    w.db.rows.side_effect = lambda _: [(0, code) for code in reversed(codes)]
    stream = Mock()
    data = np.ones(512, "f") * 0.1
    monkeypatch.setattr(follow.Endpoint, "accept_waveform", lambda self, x: None)

    def click():
        w.voice_step("CONTINUOUS")
        sample, _ = stream.read(512)
        stream.read(512)
        follow.Endpoint.accept_waveform(state(512, end=512), sample[:, 0])

    def delayed():
        w.voice_step("ASR")
        yield
        w.voice_step("VERIFIED")
        yield
        w.submit("который час", "voice")
        yield

    qt = delayed()
    app.processEvents.side_effect = lambda: next(qt, None)
    w.background_button.click.side_effect = click

    def mute():
        assert w.submit.called
        w.voice_step("INPUT_END")

    w.hard_mute.side_effect = mute
    _, route, _ = follow.trial(app, w, stream, data)
    assert route == "time"
    w.hard_mute.assert_called_once()


def test_real_qt_waits_for_slow_followup_after_source_end(
    monkeypatch, qtbot, qapp, tmp_path
):
    """Run the real callback, SegmentPump, listener and Qt delivery, no model files."""
    import sys
    from contextlib import closing
    from threading import Event

    from PySide6.QtCore import QTimer

    from aki.speech.endpoint import Segment
    from aki.ui import Window

    driver, stream = follow.callback_driver()
    monkeypatch.setitem(sys.modules, "sounddevice", driver)
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setattr("aki.voice.vad", Mock())
    ready = Event()

    def emit_two(detector, x):
        detector.ring.append(x)
        end = detector.ring.offset
        if end <= 1024:
            detector.front = Segment(x, end - 512, end, end - 512, False)

    monkeypatch.setattr(follow.Endpoint, "accept_waveform", emit_two)
    with closing(follow.Store(tmp_path)) as db:
        db.set("speak", False)
        db.set("verify", False)
        db.set("stt_primary", "vosk")
        window = Window(db, boot=False)
        monkeypatch.setattr("aki.ui.valid", lambda *args, **kwargs: True)
        qtbot.addWidget(window)
        real_step = window.voice_step
        calls = []

        def step(code):
            real_step(code)
            if code == "ASR":
                calls.append(code)
                if len(calls) == 2:
                    QTimer.singleShot(100, ready.set)

        window.voice_step = step
        texts = iter(["аки", "который час"])

        def decode(*args, **kwargs):
            text = next(texts)
            if text != "аки":
                assert ready.wait(12)
            return {"text": text, "result": [{"word": text, "conf": 1.0}]}

        window.voice.recognize = decode
        block = np.full(512, 0.1, "f")
        try:
            codes, route, timing = follow.trial(
                qapp, window, stream, block, intro=block
            )
            assert route == "time" and ready.is_set()
            assert codes.index("WAIT") < codes.index("ANY") < codes.index("MIC_OFF")
            window.submit.assert_called_once_with("который час", "voice")
            assert len(timing["asr_to_decision_ms"]) == 2
        finally:
            window.quit()
