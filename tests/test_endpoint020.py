import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from aki.speech.capture import FRAME, RATE, Stats
from aki.speech.endpoint import Endpoint


class Vad:
    """Publish scripted absolute speech positions after a few silent frames."""

    def __init__(self, spans):
        self.spans = spans
        self.reset()

    def reset(self):
        self.now = 0
        self.front = self.current_segment = None

    def accept_waveform(self, x):
        self.now += len(x)
        for start, end in self.spans:
            if self.now == start + FRAME:
                self.current_segment = SimpleNamespace(start=start)
            if self.now == end + 3 * FRAME:
                self.front = SimpleNamespace(
                    start=start, samples=np.ones(end - start, "f")
                )
                self.current_segment = None

    def is_speech_detected(self):
        return self.current_segment is not None

    def empty(self):
        return self.front is None

    def pop(self):
        self.front = None


def endpoint(spans=(), triggers=()):
    events = []
    e = Endpoint(
        Vad([(a * FRAME, b * FRAME) for a, b in spans]),
        {},
        Stats(),
        lambda _, value: events.append(value),
        "continuous",
    )
    e.wake.feed = lambda _: 0.9 if e.ring.offset // FRAME in triggers else 0
    return e, events


def run(e, count, level=0):
    found = []
    for _ in range(count):
        e.accept_waveform(np.full(FRAME, level, "f"))
        if not e.empty():
            found.append(e.front)
            e.pop()
    return found


def test_short_name_missed_by_vad_is_never_command_audio():
    e, events = endpoint(triggers=[12])
    assert not run(e, 12, 0.08)
    (first,) = run(e, 50)
    assert first.hit and first.only_wake and first.end == 12 * FRAME
    assert np.max(first.samples) == np.float32(0.08)
    assert events == ["WAKE_CANDIDATE"]
    assert not run(e, 20)
    e.reset()
    e.suppress = True
    assert not run(e, 50)
    assert len(events) == 1


def test_no_recovery_across_gap_or_during_unfinished_speech():
    e, _ = endpoint(triggers=[10])
    assert not run(e, 12, 0.05)
    e.reset()
    e.wake.feed = lambda _: 0
    assert not run(e, 40)
    e, _ = endpoint(triggers=[10])
    assert not run(e, 40, 0.05)
    assert not run(e, 40)


def test_ordinary_speech_with_prefix_wake_and_independent_requests():
    e, _ = endpoint([(18, 35), (48, 72)], [12, 54])
    first, second = run(e, 120)
    assert first.hit and second.hit
    assert not first.only_wake and not second.only_wake
    assert first.end == 35 * FRAME and second.start == 48 * FRAME


def test_related_fragments_join_but_do_not_drop_overlong_second_segment():
    e, _ = endpoint([(8, 20), (30, 44)])
    (merged,) = run(e, 100)
    assert merged.start == 8 * FRAME and merged.end == 44 * FRAME
    assert np.sum(merged.samples) == (12 + 14) * FRAME
    e, _ = endpoint([(10, 300), (315, 508)])
    first, second = run(e, 560)
    assert first.end == 300 * FRAME
    assert second.start == 315 * FRAME
    assert len(first.samples) < 16 * RATE and len(second.samples) < 16 * RATE


def test_restore_prefix_if_vad_confirmation_arrives_late():
    e, _ = endpoint([(29, 55)], [9])
    assert not run(e, 29, 0.05)
    (segment,) = run(e, 80)
    assert segment.left == 0 and segment.hit and not segment.only_wake
    assert np.all(segment.samples[: 29 * FRAME] == np.float32(0.05))


@pytest.mark.skipif(
    not os.environ.get("AKI_TEST_MODELS"),
    reason="Requires local Silero VAD and eSpeak NG 1.52",
)
def test_real_vad_stream():
    from aki.speech.wake import _prepare
    from aki.voice import vad
    from checks.wake020 import synth

    root = Path(os.environ["AKI_TEST_MODELS"])
    clips = [
        synth("ru+f3", 145, text)
        for text in (
            "Аки",
            "Аки, который час",
            "Аки, можешь пожалуйста открыть мне браузер",
        )
    ]
    stream = np.concatenate([np.pad(x, (16000, 32000)) for x in clips] * 2)
    e = Endpoint(
        vad(root, 330, minimum=160), {}, Stats(), lambda *_: None, "continuous"
    )
    e.wake._configure(
        {}, *_prepare([synth("ru+f3", rate, "Аки") for rate in range(130, 230, 10)])
    )
    for _ in range(2):
        e.reset()
        outputs = []
        for i in range(0, len(stream) - FRAME + 1, FRAME):
            e.accept_waveform(stream[i : i + FRAME])
            if not e.empty():
                s = e.front
                assert np.array_equal(
                    s.samples, stream[s.left : s.left + len(s.samples)]
                )
                outputs.append(s)
                e.pop()
        assert len(outputs) == 6
        assert all(s.hit for s in outputs)
        assert all(not outputs[i].only_wake for i in (1, 2, 4, 5))


def test_voice_continues_beyond_short_wake_without_silero():
    # Quiet speech can stay below Silero for the entire phrase.
    e, _ = endpoint(triggers=[12])
    for i in range(42):
        assert not run(e, 1, 0.05 * (-1) ** i)
    (recovered,) = run(e, 25)
    assert recovered.hit and not recovered.only_wake
    assert recovered.confirm_only
    assert np.count_nonzero(recovered.samples) == 42 * FRAME
    assert not run(e, 50)


def test_never_recover_a_truncated_long_conversation():
    e, _ = endpoint(triggers=[12])
    assert not run(e, 150, 0.05)
    assert not run(e, 50)
