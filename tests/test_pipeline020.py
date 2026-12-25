from queue import Queue
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki.speech.capture import FRAME, Capture, Stats
from aki.speech.endpoint import Segment
from aki.speech.pipeline import Packet, SegmentPump


class Detector:
    def __init__(self):
        self.ring = SimpleNamespace(offset=0)
        self.front = None
        self.count = 0
        self.ready = Event()

    def accept_waveform(self, x):
        self.count += 1
        self.ring.offset += FRAME
        if x[0] > 0.2:
            self.front = Segment(x, 0, FRAME, 0, True)
        if self.count == 100:
            self.ready.set()

    def reset(self):
        self.ring.offset = 0

    def empty(self):
        return self.front is None

    def pop(self):
        self.front = None


def setup():
    generation = [0]
    c = Capture(16000, lambda: generation[0], Event(), Stats(), capacity=4)
    d = Detector()
    filters = Mock()
    filters.process.side_effect = lambda x, *_: x
    pending = Queue()

    def read():
        value = pending.get(timeout=2)
        if isinstance(value, Exception):
            raise value
        c.callback(
            np.full((FRAME, 1), value, "f"),
            FRAME,
            None,
            SimpleNamespace(input_overflow=False),
        )
        return c.read(FRAME)

    return SegmentPump(c, d, filters, Mock(), read, "continuous"), pending, generation


def test_second_request_survives_long_inference():
    pump, pending, _ = setup()
    with pump:
        pending.put(0.7)
        assert pump.next().segment.samples[0] == pytest.approx(0.7)
        # Over three seconds of input before the ASR consumer runs again.
        for _ in range(98):
            pending.put(0)
        pending.put(0.5)
        assert pump.detector.ready.wait(2)
        assert pump.next().segment.samples[0] == pytest.approx(0.5)
        assert not pump.capture.stats.lost
        pending.put(OSError("device disconnected"))
        with pytest.raises(OSError):
            pump.next()
    assert not pump.thread.is_alive()


def test_first_fresh_frame_is_not_lost_on_shortcut():
    pump, pending, generation = setup()
    with pump:
        pending.put(0.4)
        assert pump.next().epoch == 0
        generation[0] = 1
        pending.put(0.8)
        fresh = pump.next()
        assert fresh.epoch == 1 and fresh.segment.samples[0] == pytest.approx(0.8)
        pump.filters.reset.assert_called_once()
        pending.put(OSError())


def test_backlog_and_expiry_invalidate_invitation():
    pump, _, _ = setup()
    packet = Packet(0, 0, monotonic(), False, Segment(np.zeros(512), 0, 512, 0, False))
    for _ in range(3):
        pump._send(packet)
    assert pump.next().gap and pump.ready.empty()
    assert pump.capture.stats.dropped_segments == 3
    pump._send(Packet(0, 0, monotonic() - 7, False, packet.segment))
    assert pump.next().gap
    pump._send(packet)
    pump.reset()
    assert pump.next() is None
