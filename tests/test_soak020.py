"""Deterministic, bounded soak harness and optional local integration replay."""

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from aki.speech.capture import FRAME, RATE, Stats
from aki.speech.endpoint import Endpoint
from checks import soak020 as soak


class SilentVad:
    def __init__(self):
        self.blocks = 0

    def accept_waveform(self, samples):
        assert samples.shape == (FRAME,) and samples.dtype == np.float32
        self.blocks += 1

    def is_speech_detected(self):
        return False

    def empty(self):
        return True

    def reset(self):
        self.blocks = 0


@pytest.fixture
def short_run(monkeypatch):
    data = {
        (v, n, phrase): np.zeros(8192, "f")
        for v in soak.VOICES
        for n in (*soak.RATES, *soak.CALIBRATION)
        for phrase in (*soak.POSITIVE, *soak.NEGATIVE)
    }
    monkeypatch.setattr(soak, "vad", lambda *a, **kw: SilentVad())
    monkeypatch.setattr(soak, "_prepare", lambda clips: ([], [], 0.75))
    monkeypatch.setattr("aki.speech.wake.Detector._configure", lambda *a: None)
    return soak.Runner(None, data, soak.VOICES[0])


def test_scenarios_reproduce_and_cover_distinct_calibration_rates():
    assert not set(soak.CALIBRATION).intersection(soak.RATES)
    assert not set(soak.NEGATIVE).intersection(soak.POSITIVE)
    assert soak.SIZE % FRAME == 0 and soak.HOUR * soak.SIZE == RATE * 3600
    rng = np.random.default_rng(52)
    samples = {(soak.VOICES[0], soak.RATES[0], soak.NEGATIVE[0]): np.ones(500, "f")}
    _, label, x = soak.scenario(samples, 3, rng)
    assert label == soak.NEGATIVE[0]
    assert np.count_nonzero(x) == 500
    assert np.array_equal(x, soak.scenario(samples, 3, np.random.default_rng(52))[2])


def test_false_candidate_is_not_a_command_or_a_recognizer_result(short_run):
    runner = short_run
    e = runner.endpoint
    # One isolated candidate, one false detection in 24 s, no dispatch.
    e.wake.feed = lambda _: 0.99 if e.ring.offset == 10 * FRAME else 0
    report = soak.background(runner, len(soak.KINDS))
    assert report["blocks"] == 750 == e.detector.blocks
    assert report["audio_seconds"] == 24
    assert report["total"]["candidates"] == report["total"]["isolated"] == 1
    assert report["total"]["tagged_slots"] == 1
    assert report["candidates_per_hour"] == 150
    assert report["tagged_slot_fraction"] == 1 / 6
    assert report["candidate_slot_fraction"] == 1 / 6
    assert report["classes"]["silence"]["candidates"] == 1
    assert all(row["slots"] == 1 for row in report["classes"].values())
    assert report["sampled_peak_rss"] >= report["start_rss"]
    assert report["sampled_peak_rss"] >= report["end_rss"] > 0
    p = report["block_us"]
    assert 0 <= p["p50"] <= p["p95"] <= p["p99"]


def test_ring_stays_bounded_through_52_negative_windows(short_run):
    with pytest.raises(ValueError):
        soak.background(short_run, 0)
    data = soak.background(short_run, 52)
    ring = short_run.endpoint.ring
    assert data["blocks"] == 6500
    assert ring.offset == 52 * soak.SIZE
    assert len(ring.blocks) == ring.blocks.maxlen
    assert ring.prefix is None
    assert not data["candidate_slot_fraction"]


def test_negative_trial_counts_endpoints_and_terminates(short_run, monkeypatch):
    with pytest.raises(RuntimeError, match="Insufficient"):
        short_run.until_segments(2)
    results = iter((0, 1, 0, 1))
    monkeypatch.setattr(
        short_run, "slot", lambda _: {"slots": 1, "segments": next(results)}
    )
    assert short_run.until_segments(2) == {"slots": 4, "segments": 2}


def test_overflow_clears_pending_name_and_all_audio():
    e = Endpoint(SilentVad(), {}, Stats(), lambda *_: None, "continuous")
    e.wake.feed = lambda _: 0.95
    e.accept_waveform(np.zeros(FRAME, "f"))
    assert e.hit and e.snapshot is not None
    e.pending = SimpleNamespace(start=0)
    assert soak.overflow(e) > 0
    assert e.pending is None and e.snapshot is None and not e.ring.blocks
    assert e.wake.last_score == 0 and not e.ring.offset


def test_percentiles_are_nearest_rank():
    assert soak.percentiles(np.zeros(10, int)) == {}
    assert soak.percentiles(np.array([50, 45, 5])) == {"p50": 0, "p95": 1, "p99": 2}


@pytest.mark.skipif(
    not (os.getenv("AKI_TEST_MODELS") and os.getenv("AKI_SOAK_FIXTURES")),
    reason="Requires a local Silero model and the synthetic wake020 NPZ",
)
@pytest.mark.parametrize("voice", soak.VOICES)
def test_repeated_burst_with_silero(voice):
    data = soak.fixtures(Path(os.environ["AKI_SOAK_FIXTURES"]))
    r = soak.Runner(Path(os.environ["AKI_TEST_MODELS"]), data, voice)
    result = r.burst()
    assert result["negative"]["slots"] == 52
    reference = result["before"]
    assert reference["candidate_slots"] >= 29
    assert reference["tagged_slots"] >= 29
    assert result["negative_to_52_segments"]["segments"] == 52
    for phase in ("after", "after_gap", "after_52_segments"):
        assert result[phase]["candidate_slots"] == reference["candidate_slots"]
        assert result[phase]["tagged_slots"] == reference["tagged_slots"]
    assert result["gap_blocks"] > 0
