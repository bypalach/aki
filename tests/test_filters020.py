"""Signal-path unit tests. No real microphone, speakers, or desktop actions."""

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
import soxr

from aki.speech.capture import FRAME, RATE
from aki.speech.filters import FilterChain, PlaybackReference
from aki.speech.lab import dbfs


def random_signal(count=FRAME, seed=235):
    return np.random.default_rng(seed).normal(0, 0.1, count).astype("f")


def run(chain, x, n=FRAME):
    return np.concatenate([chain.process(x[i : i + n]) for i in range(0, len(x), n)])


def test_default_and_malformed_options_preserve_exact_samples():
    x = random_signal()
    source = x.copy()
    for db in ({}, {"highpass": 1, "echo_filter": "ok", "noise_gate": "True"}):
        filters = FilterChain(db)
        for _ in range(32):
            y = filters.process(x, 0.0)
            assert np.array_equal(y, source) and y.dtype == np.float32
            assert filters.metrics.gain_db == 0
            assert filters.metrics.lag_ms is None
        assert filters.metrics.rms_db == dbfs(x)
        clipped = filters.process(np.array([-1.1, 1.2], "f"))
        assert filters.metrics.clipped
        assert np.array_equal(clipped, [-1, 1])
        for invalid in ([np.inf], [np.nan], [], [[1]], np.zeros(FRAME + 1)):
            with pytest.raises(ValueError):
                filters.process(invalid)


def test_filter_state_resets_and_highpass_is_chunk_independent():
    samples = random_signal(8000)
    chain = FilterChain({"highpass": True})
    y = run(chain, samples)
    assert not np.array_equal(samples, y)
    chain.reset()
    np.testing.assert_allclose(run(chain, samples, 173), y, atol=1e-6)
    chain.process(np.ones(512, "f"))
    chain.reset()
    assert not chain.process(np.zeros(512, "f")).any()
    edge = np.concatenate((np.ones(256, "f"), -np.ones(256, "f")))
    assert np.max(abs(chain.process(edge))) <= 1 and chain.metrics.clipped


def test_highpass_rejects_dc_and_rumble_retains_midband():
    for hz, lo, hi in [(20, -11.3, -11.1), (70, -3.05, -2.95), (900, -0.1, 0)]:
        x = (0.1 * np.sin(np.arange(RATE) * 2 * np.pi * hz / RATE)).astype("f")
        y = run(FilterChain({"highpass": True}), x)
        assert lo < dbfs(y[8000:]) - dbfs(x[8000:]) < hi
    assert (
        np.max(abs(run(FilterChain({"highpass": True}), np.ones(RATE, "f"))[-128:]))
        < 1e-6
    )


def test_expander_soft_open_at_onset_and_reset():
    chain = FilterChain({"noise_gate": True})
    x = random_signal() * 0.03
    for _ in range(7):
        assert np.array_equal(chain.process(x), x)
    for _ in range(30):
        y = chain.process(x)
    assert -6.03 < dbfs(y) - dbfs(x) < -5.97
    assert -6.03 < chain.metrics.gain_db < -5.97
    # Simultaneous talk must not pre-train a gate on the speaker's own TTS.
    assert np.array_equal(chain.process(x, 0, speaking=True), x)
    loud = x * 5
    np.testing.assert_array_equal(chain.process(loud)[32:], loud[32:])
    assert np.array_equal(chain.process(x), x)
    chain.reset()
    assert np.array_equal(chain.process(x), x)


@pytest.mark.parametrize("rate", [16000, 24000, 44100, 48000])
@pytest.mark.parametrize("gain", [0.4, -0.25])
def test_echo_is_matched_by_audio_and_monotonic_time_across_devices(rate, gain):
    original = random_signal(RATE // 2)
    # Source has limited bandwidth, a duplicated stereo endpoint and slight jitter.
    source = soxr.resample(soxr.resample(original, RATE, 10000), 10000, RATE)
    playback = soxr.resample(source, RATE, rate)
    ref = PlaybackReference()
    for i in range(0, len(playback), 768):
        block = playback[i : i + 768]
        ref.write(
            np.column_stack((block, block)),
            rate,
            9 + i / rate + 0.002 * np.sin(i),
            last=i + len(block) == len(playback),
        )
    chain = FilterChain({"echo_filter": True}, ref)
    for i in (512, 1347, 4768, 7244):
        x = source[i : i + FRAME] * gain
        mic = x.copy()
        stamp = 9 + i / RATE + 0.057
        y = chain.process(x, stamp, True)
        assert chain.metrics.lag_ms == pytest.approx(57, abs=0.063)
        assert chain.metrics.echo_db > 20
        assert dbfs(y) < dbfs(x) - 20
        assert np.array_equal(x, mic)
        assert dbfs(y) > -120
    # A disconnected microphone or a new utterance cannot reuse an old reference.
    ref.clear()
    assert np.array_equal(chain.process(x, stamp, True), x)


def test_missing_stale_and_unrelated_reference_are_noops():
    x = random_signal()
    ref = PlaybackReference()
    chain = FilterChain({"echo_filter": True}, ref)
    assert np.array_equal(chain.process(x, 0, True), x)
    ref.write(x, RATE, 1)
    for stamp, speaking in [(None, True), (1, False), (1.3, True), (np.nan, True)]:
        assert np.array_equal(chain.process(x, stamp, speaking), x)
        assert chain.metrics.lag_ms is None
    for i in range(30):
        mixed = random_signal(seed=i) + x * 0.1
        assert np.array_equal(chain.process(mixed, 1.02, True), mixed)
    assert dbfs(chain.process(x, 1.02, True)) < dbfs(x) - 20
    ref.write(np.zeros(FRAME, "f"), RATE, 2)
    assert np.array_equal(chain.process(x, 1.02, True), x)
    chain.process(x, 3, False)
    assert ref.window(2, FRAME) is None


def test_reference_window_bounded_during_concurrent_playback_and_clears():
    ref = PlaybackReference()
    x = random_signal()

    def writer():
        for i in range(1024):
            ref.write(x, RATE, i * FRAME / RATE)
            if i % 251 == 0:
                ref.clear()

    def reader():
        chain = FilterChain({"echo_filter": True}, ref)
        for i in range(1024):
            assert np.isfinite(chain.process(x, i * FRAME / RATE, True)).all()

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(fn) for fn in (writer, reader)]
        for future in futures:
            future.result(timeout=10)
    assert ref.window(0, FRAME) is None
    assert ref.window(1023 * FRAME / RATE, FRAME) is not None


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_capture_soxr_delay_and_dac_reference_share_adc_clock(rate, monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    from aki.speech.capture import Capture, Stats

    # Simulate a microphone loopback. Deliberately collect packets before
    # decoding. Processing time is not the ADC timestamp.
    x = random_signal(12288)
    source = soxr.resample(soxr.resample(x, RATE, 9000), 9000, rate)
    capture = Capture(rate, lambda: 0, Event(), Stats(), playback=lambda: True)
    reference = PlaybackReference()
    chain = FilterChain({"echo_filter": True}, reference)
    for i in range(0, len(source), 768):
        reference.write(
            source[i : i + 768], rate, 211 + i / rate, last=i + 768 >= len(source)
        )
    blocksize = round(rate * FRAME / RATE)
    for i in range(0, len(source), blocksize):
        packet = source[i : i + blocksize, None] * 0.3
        # PortAudio time has a different origin from our monotonic DAC clock.
        timing = SimpleNamespace(
            inputBufferAdcTime=1500 + i / rate, currentTime=1500 + i / rate + 0.032
        )
        now = 211 + i / rate + 0.032 + 0.035
        monkeypatch.setattr("aki.speech.capture.monotonic", lambda now=now: now)
        capture.callback(
            packet, len(packet), timing, SimpleNamespace(input_overflow=False)
        )
    for _ in range(19):
        mic, overflow = capture.read(blocksize)
        assert capture.speaking and not overflow
        chain.process(mic[:, 0], capture.frame_start, capture.speaking)
        assert chain.metrics.echo_db > 20
        assert chain.metrics.lag_ms == pytest.approx(35, abs=0.1)
