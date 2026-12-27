"""Short-command verification must not fill missing frames with ASR context."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki.speech.recognition import alternative, voiced_frames


def shaped(seed, rows, center=50):
    """Reproducible frication with a broad resonance around 5 kHz."""
    rng = np.random.default_rng(seed)
    power = np.fft.rfft(rng.normal(size=(rows, 160)))
    power *= 0.15 + np.exp(-0.5 * ((np.arange(81) - center) / 8) ** 2)
    wave = np.fft.irfft(power)
    return wave / wave.std(axis=1, keepdims=True)


def utterance(strong=60, tail=None, *, anchor=True):
    t = np.arange(160) / 16000
    vowel = np.sin(2 * np.pi * 300 * t) * np.sqrt(2)
    strong_frames = np.tile(0.15 * vowel, (strong, 1))
    if anchor:
        strong_frames[-3:] = shaped(4, 3) * np.array([0.009, 0.008, 0.007])[:, None]
        strong_frames[-3:] += vowel * np.array([0.006, 0.004, 0.003])[:, None]
    if tail is None:
        tail = shaped(8, 10) * 0.0048
        tail[-4:] *= np.array([0.75, 0.5, 0.25, 0.1])[:, None]
    return np.pad(np.vstack((strong_frames, tail)).ravel(), (1600, 3200)).astype("f")


def frame_count(x, *, mode="once", segment=True, text="который час"):
    rec = Mock(guard=nullcontext())
    pool = SimpleNamespace(transcribe=Mock(return_value=text))
    voice = SimpleNamespace(pool=pool, rec=rec, db={"verify": True})
    audio = np.pad(x, (5000, 5000)) if segment else x
    alternative(voice, "giga", audio, mode, x if segment else None)
    pool.transcribe.assert_called_once_with("giga", audio)
    assert rec.identify.call_args.args[0] is x
    return rec.identify.call_args.kwargs["frames"]


@pytest.mark.parametrize("mode", ["once", "continuous"])
def test_quiet_final_fricative_on_real_segment_only(mode):
    x = utterance()
    assert voiced_frames(x) == 60
    assert frame_count(x, mode=mode) == 66
    assert frame_count(x, mode=mode, segment=False) == 60
    assert frame_count(x, mode=mode, text="") == 60
    assert frame_count(x, mode="enroll") == 60


def test_only_contiguous_supported_frames_can_count():
    tail = shaped(8, 6) * 0.0048
    assert frame_count(utterance(anchor=False)) == 60
    assert frame_count(utterance(strong=58)) < 65
    assert frame_count(utterance(strong=65)) == 65
    tail[4] = 0
    assert frame_count(utterance(tail=tail)) < 65
    tail[:] = 0.001 * shaped(8, 6)
    assert frame_count(utterance(tail=tail)) == 60
    clipped = utterance()
    clipped[1600:2200] = np.sign(clipped[1600:2200])
    assert frame_count(clipped) == voiced_frames(clipped)


def test_negative_coloured_noise_at_near_threshold_levels():
    rng = np.random.default_rng(123)
    for _ in range(32):
        white = rng.normal(size=(10, 160))
        for tail in (
            white,
            np.diff(white, axis=1, prepend=0),
            np.cumsum(white, axis=1),
        ):
            wave = 0.0048 * tail / tail.std(axis=1, keepdims=True)
            wave[-4:] *= np.array([0.75, 0.5, 0.25, 0.1])[:, None]
            x = utterance(strong=64, tail=wave)
            assert voiced_frames(x) == frame_count(x) == 64


def test_padding_hum_tones_clicks_and_noise_are_not_speech():
    t = np.arange(160) / 16000
    zero = np.zeros((10, 160))
    click = zero.copy()
    click[:, 50] = 0.06
    for tail in [
        zero,
        click,
        zero + 0.12,
        *[zero + 0.0068 * np.sin(2 * np.pi * f * t) for f in (100, 300, 4800)],
    ]:
        x = utterance(strong=64, tail=tail)
        assert voiced_frames(x) == frame_count(x) == 64


def test_matching_envelope_with_changed_spectrum_is_not_a_continuation():
    # The same RMS and decay are not enough if the dominant band jumps.
    for center in (36, 68):
        tail = shaped(8, 10, center) * 0.0048
        tail[-4:] *= np.array([0.75, 0.5, 0.25, 0.1])[:, None]
        x = utterance(strong=64, tail=tail)
        assert frame_count(x) == 64


def test_sustained_or_truncated_noise_is_not_a_fading_final_consonant():
    x = utterance(strong=64, tail=shaped(8, 10) * 0.0048)
    assert frame_count(x) == 64
    assert frame_count(x[: (10 + 64 + 6) * 160]) == 64


def test_count_does_not_depend_on_one_last_loud_consonant_frame():
    # A louder frame inside the quiet consonant may be in a neighbouring
    # 10 ms bin. It was already counted by the ordinary gate.
    x = utterance()
    x[(10 + 60 + 1) * 160 : (10 + 60 + 2) * 160] *= 1.2
    assert voiced_frames(x) == 61
    assert frame_count(x) == 66


def test_verification_is_not_enabled_for_an_unverified_session():
    x = utterance()
    rec = Mock(guard=nullcontext())
    pool = SimpleNamespace(transcribe=Mock(return_value="который час"))
    voice = SimpleNamespace(pool=pool, rec=rec, db={"verify": False})
    result = alternative(voice, "small", x, "continuous", x)
    assert result["signal_ok"]
    rec.identify.assert_not_called()
