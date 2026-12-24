from types import SimpleNamespace
from threading import Event
import numpy as np
import pytest
from aki.speech.capture import Capture, Stats, Ring


def push(c, x):
    c.callback(x[:, None], len(x), None, SimpleNamespace(input_overflow=False))


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_stream(rate):
    c = Capture(rate, lambda: 1, Event(), Stats(), capacity=100)
    for x in np.array_split(
        np.sin(2 * np.pi * 440 * np.arange(rate * 2) / rate).astype("f"), 64
    ):
        push(c, x)
    y = np.concatenate([c.read(512)[0][:, 0] for i in range(58)])
    assert (
        np.max(abs(y[100:] - np.sin(2 * np.pi * 440 * np.arange(100, len(y)) / 16000)))
        < 0.001
    )


def test_gap_epoch():
    epoch = [0]
    c = Capture(16000, lambda: epoch[0], Event(), Stats(), capacity=2)
    for i in range(10):
        push(c, np.ones(512))
    assert c.read(512)[1] and c.stats.lost == 9
    epoch[0] += 1
    push(c, np.zeros(512))
    assert not c.read(512)[0].any()
    c.cancel.set()
    with pytest.raises(InterruptedError):
        c.read(512)


def test_ring():
    ring = Ring(2)
    for i in range(10):
        ring.append(np.ones(512))
    ring.pin(4096)
    for i in range(5000):
        ring.append(np.zeros(512))
    assert len(ring.blocks) <= 63
    assert ring.finish(4096, np.ones(1024)).sum() == 4224
    ring.clear()
    assert not ring.blocks and not ring.offset


def test_change_during_blocking_read_cannot_strand_consumer():
    """A hotkey may arrive between generation check and Queue.get."""
    from concurrent.futures import ThreadPoolExecutor

    epoch = [0]
    c = Capture(16000, lambda: epoch[0], Event(), Stats())
    waiting = Event()
    get = c.queue.get

    def intercept(*args, **kwargs):
        waiting.set()
        return get(*args, **kwargs)

    c.queue.get = intercept
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(c.read, 512)
        assert waiting.wait(2)
        epoch[0] += 1
        push(c, np.full(512, 0.5))
        x, gap = future.result(timeout=2)
        assert not gap and c.generation == 1
        assert np.all(x == 0.5)


def test_playback_boundaries_are_fixed_at_acquisition():
    playing = Event()
    stats = Stats()
    c = Capture(16000, lambda: 0, Event(), stats, playback=playing.is_set)
    playing.set()
    push(c, np.ones(780))
    playing.clear()
    push(c, np.zeros(512))
    # Data is read after TTS finishes. No residual samples are reused.
    assert c.read(512)[0].all() and c.speaking
    assert not c.read(512)[0].any() and not c.speaking
    assert stats.lost == 0


def test_timestamps_include_adc_delay(monkeypatch):
    monkeypatch.setattr("aki.speech.capture.monotonic", lambda: 100)
    c = Capture(16000, lambda: 0, Event(), Stats())
    timing = SimpleNamespace(currentTime=45, inputBufferAdcTime=44.90)
    c.callback(
        np.ones((1024, 1), "f"), 1024, timing, SimpleNamespace(input_overflow=False)
    )
    c.read(512)
    assert c.frame_start == pytest.approx(99.90)
    c.read(512)
    assert c.frame_start == pytest.approx(99.932)
