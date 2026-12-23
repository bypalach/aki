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
