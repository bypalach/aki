"""One PortAudio producer. Only the consumer touches the DSP and recognizers."""

from collections import deque
from dataclasses import dataclass
from queue import Empty, Full, Queue
from time import monotonic

import numpy as np
import soxr

from .lab import mono

RATE = 16000
FRAME = 512


@dataclass
class Stats:
    rate: int = 0
    lost: int = 0
    queued: int = 0
    segment: int = 0
    dropped_segments: int = 0
    latency_ms: float = 0
    wake_score: float = 0
    start: int = 0
    end: int = 0


class Capture:
    """Drop oldest on saturation. Never cross a generation or a dropped frame."""

    def __init__(self, rate, epoch, cancel, stats, capacity=63, *, playback=None):
        self.queue = Queue(capacity)
        self.rate = stats.rate = rate
        self.epoch = epoch
        self.cancel = cancel
        self.stats = stats
        self.sequence = self.last = 0
        self.playback = playback
        self.speaking = False
        self.stamp = self.frame_start = monotonic()
        self.reset()

    def reset(self):
        self.converter = (
            soxr.ResampleStream(self.rate, RATE, 1, dtype="float32", quality="HQ")
            if self.rate != RATE
            else None
        )
        self.tail = np.empty(0, "f")
        self.generation = self.epoch()

    def callback(self, data, frames, timing, status):
        self.sequence += 1
        stamp = monotonic()
        # PortAudio reports ADC time in its own clock domain. Transfer only
        # the relative age, and fall back to the packet duration on fake/
        # incomplete clocks (common on Windows shared devices).
        age = (
            timing.currentTime - timing.inputBufferAdcTime if timing is not None else 0
        )
        if not 0 < age <= 1:
            age = frames / self.rate
        packet = (
            self.sequence,
            self.epoch(),
            stamp,
            stamp - age,
            self.playback() if self.playback else False,
            bool(status.input_overflow),
            data.copy(),
        )
        try:
            self.queue.put_nowait(packet)
        except Full:
            try:
                self.queue.get_nowait()
            except Empty:
                # Consumer won the race. This producer owns the free slot.
                self.stats.queued = 0
            self.queue.put_nowait(packet)

    def read(self, _):
        if self.generation != self.epoch():
            self.reset()
        while len(self.tail) < FRAME:
            if self.cancel.is_set():
                raise InterruptedError()
            try:
                seq, generation, stamp, adc, speaking, gap, data = self.queue.get(
                    timeout=0.75
                )
            except Empty:
                raise OSError("device disconnected") from None
            self.stats.queued = self.queue.qsize()
            skipped = seq - self.last - 1
            self.last = seq
            # The consumer may have been asleep in get() across stop(), TTS
            # or a hotkey. Do not keep waiting for an obsolete generation.
            if self.generation != self.epoch():
                self.reset()
            if generation != self.generation:
                continue
            if skipped or gap or monotonic() - stamp > 2:
                self.stats.lost += skipped + 1
                self.reset()
                return None, True
            if speaking != self.speaking:
                self.reset()
                self.speaking = speaking
            self.stamp = stamp
            samples = mono(data)
            if self.converter:
                samples = self.converter.resample_chunk(samples)
            self.tail = np.concatenate((self.tail, samples))
            delayed = self.converter.delay() if self.converter else 0
            self._next_frame = (
                adc + len(data) / self.rate - (delayed + len(self.tail)) / RATE
            )
        x, self.tail = self.tail[:FRAME], self.tail[FRAME:]
        self.frame_start = self._next_frame
        self._next_frame += FRAME / RATE
        return np.clip(x, -1, 1)[:, None], False


class Ring:
    """Rolling context plus a pinned prefix while Silero is in speech."""

    def __init__(self, seconds):
        self.blocks = deque(maxlen=round(min(5, max(0.5, seconds)) * RATE / FRAME))
        self.clear()

    def clear(self):
        self.blocks.clear()
        self.offset = self.used = 0
        self.prefix = None

    def append(self, x):
        self.blocks.append(x)
        self.offset += len(x)

    def window(self, left, right):
        data = np.concatenate(tuple(self.blocks))
        base = self.offset - len(data)
        return data[max(0, left - base) : max(0, right - base)]

    def pin(self, start):
        if self.prefix is None:
            self.prefix = (start, self.window(max(self.used, start - 3200), start))

    def finish(self, start, samples):
        end = start + len(samples)
        self.pin(start)
        prefix = (
            self.prefix[1]
            if self.prefix[0] == start
            else self.window(max(self.used, start - 3200), start)
        )
        self.prefix = None
        tail = self.window(end, end + 1600)
        self.used = end + len(tail)
        return np.concatenate((prefix, samples, tail))
