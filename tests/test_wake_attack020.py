"""An acoustic candidate is measured here, never an authorized action."""

import os

import numpy as np
import pytest

from aki.speech import wake
from checks import soak020
from checks.wake020 import detect


@pytest.fixture(scope="module")
def samples():
    path = os.getenv("AKI_SOAK_FIXTURES")
    if not path:
        pytest.skip("Requires cached Russian eSpeak NG fixtures")
    return soak020.fixtures(path)


@pytest.mark.parametrize(
    "voice,text,rate,offset",
    [
        ("ru+m3", "Баки", 215, 128),
        ("ru+m3", "Таки", 215, 96),
        ("ru+f3", "Таки", 215, 96),
        ("ru+f3", "Какие", 145, 48),
        ("ru+f3", "Какие", 175, 144),
        ("ru+m3", "Активация", 145, 32),
        ("ru+m3", "Активация", 215, 32),
    ],
)
def test_competing_onset_is_not_a_wake(samples, voice, text, rate, offset):
    d = wake.Detector({})
    clips = [samples[voice, r, "Аки"] for r in soak020.CALIBRATION]
    d._configure({}, *wake._prepare(clips))
    assert detect(d, samples[voice, rate, text], offset) < d.threshold
    assert detect(d, samples[voice, rate, "Аки"] * 0.05, offset) >= d.threshold


@pytest.mark.parametrize("voice", soak020.VOICES)
def test_no_cooldown_for_a_rejected_competitor(samples, voice):
    d = wake.Detector({})
    d._configure(
        {}, *wake._prepare([samples[voice, r, "Аки"] for r in soak020.CALIBRATION])
    )
    bad = samples[voice, 215, "Таки"]
    good = samples[voice, 175, "Акикоторыйчас"]
    x = np.r_[np.zeros(4096 + 96), bad, np.zeros(1600), good, np.zeros(1024)]
    events = [i for i in range(0, len(x) - 511, 512) if d.feed(x[i : i + 512])]
    assert len(events) == 1
    assert events[0] >= len(x) - len(good) - 1024


def test_vowel_support_preserves_soft_onsets_but_rejects_a_preceding_burst():
    d = wake.Detector({})
    first = np.eye(wake.BANDS, dtype="f")[1]
    other = np.eye(wake.BANDS, dtype="f")[8]
    d.vowels = np.tile(wake._onset(first[None, :]), (10, 1))
    d.min_vowel = 0.8
    # A soft beginning with a different spectrum and steady background.
    start = 10
    end = start + wake.STEPS
    d.rms[start - 5 : start] = 0.055
    d.rms[start:end] = [
        0.2,
        0.36,
        0.55,
        0.9,
        1,
        0.7,
        0.2,
        0.1,
        0,
        0,
        0.2,
        0.3,
        0.6,
        0.8,
        0.5,
        0.2,
    ]
    d.features[start] = other
    d.features[start + 1 : end] = first
    ref = np.tile(first, (wake.STEPS, 1))
    assert d._consistent(start, end, ref, ref)
    for index in (0, 1):
        shape = ref.copy()
        shape[index] = other
        assert not d._consistent(start, end, shape, ref)
    d.features[start - 1] = first
    assert not d._consistent(start, end, ref, ref)
    d.features[start - 1] = 0
    d.features[start] = first
    assert d._consistent(start, end, ref, ref)
    d.rms[start - 5 : start] = [0.01, 0.06, 0.06, 0.02, 0.04]
    assert not d._consistent(start, end, ref, ref)
    d.rms[start - 5 : start] = 0
    d.rms[start:end] = 0
    d.rms[start + 3] = d.rms[end - 2] = 1
    assert not d._consistent(start, end, ref, ref)
