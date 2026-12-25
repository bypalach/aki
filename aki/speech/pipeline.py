"""Run streaming DSP, wake and endpointing even while a sentence is decoding."""

from dataclasses import dataclass
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic

from .capture import FRAME, RATE
from .endpoint import Segment


@dataclass(frozen=True)
class Packet:
    epoch: int
    reset: int
    stamp: float
    speaking: bool
    segment: Segment | None = None
    began: float = 0
    gap: bool = False


class SegmentPump:
    """One DSP owner, one consumer. Only complete segments cross the queue.

    A discontinuity invalidates both pending speech and a preceding invitation.
    Never build an unbounded command backlog on slow CPUs.
    """

    def __init__(self, capture, detector, filters, observe, read, mode):
        self.capture = capture
        self.detector = detector
        self.filters = filters
        self.observe = observe
        self.read = read
        self.mode = mode
        self.ready = Queue(2)
        self.stop = Event()
        self.revision = 0
        self.thread = Thread(target=self._run, name="AKI-VAD", daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()

    def reset(self):
        # The streaming worker is the sole writer of the actual DSP state.
        self.revision += 1

    def _send(self, item):
        try:
            self.ready.put_nowait(item)
        except Full:
            for _ in range(self.ready.maxsize):
                try:
                    discarded = self.ready.get_nowait()
                except Empty:
                    break
                if isinstance(discarded, Packet) and discarded.segment is not None:
                    self.capture.stats.dropped_segments += 1
            if isinstance(item, Packet) and item.segment is not None:
                self.capture.stats.dropped_segments += 1
            if isinstance(item, Packet):
                item = Packet(
                    item.epoch, item.reset, item.stamp, item.speaking, gap=True
                )
            self.ready.put_nowait(item)

    def _run(self):
        c, detector = self.capture, self.detector
        state = (c.generation, self.revision, False)
        try:
            while not self.stop.is_set() and not c.cancel.is_set():
                x, gap = self.read()
                if self.stop.is_set() or c.cancel.is_set():
                    break
                current = (c.generation, self.revision, c.speaking)
                if gap or current != state:
                    detector.reset()
                    self.filters.reset()
                    if gap or current[2] != state[2]:
                        self._send(Packet(*current[:2], c.stamp, c.speaking, gap=gap))
                    state = current
                if gap or c.speaking and self.mode != "continuous":
                    continue
                x = self.filters.process(x[:, 0], c.frame_start, c.speaking)
                self.observe(x, c.speaking)
                detector.suppress = c.speaking
                detector.accept_waveform(x)
                if detector.empty():
                    continue
                segment = detector.front
                detector.pop()
                began = (
                    c.frame_start
                    - (detector.ring.offset - FRAME - segment.start) / RATE
                )
                self._send(Packet(*current[:2], c.stamp, c.speaking, segment, began))
        except Exception as exc:  # noqa: BLE001 - relay worker failure to caller
            # Driver loss must reach the outer reconnect loop.
            self._send(exc)

    def next(self):
        try:
            item = self.ready.get(timeout=0.1)
        except Empty:
            return None
        if isinstance(item, Exception):
            raise item
        if item.reset != self.revision or item.epoch != self.capture.epoch():
            return None
        if item.segment is not None and monotonic() - item.stamp > 6:
            self.capture.stats.dropped_segments += 1
            return Packet(item.epoch, item.reset, item.stamp, item.speaking, gap=True)
        return item
