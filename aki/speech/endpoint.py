"""Silero boundaries in sample time, with streaming acoustic candidates."""

from types import SimpleNamespace

import numpy as np

from .capture import Ring, RATE
from .wake import Detector


class Endpoint:
    def __init__(self, detector, db, stats, notify, mode):
        self.detector = detector
        self.ring = Ring(db.get("ring_seconds", 2))
        self.stats = stats
        self.wake = Detector(db if mode in ("once", "continuous", "wake_test") else {})
        self.notify = notify
        if self.wake.error:
            notify("error", self.wake.error)
        self.pause = db.get("command_pause_ms", 650)
        self.adapt = db.get("adaptive_pause", True)
        self.clear()

    def clear(self):
        self.ring.clear()
        self.wake.reset()
        self.hit = None
        self.front = self.pending = None
        self.until = 0
        self.active = False

    def reset(self):
        self.detector.reset()
        self.clear()

    def accept_waveform(self, x):
        self.ring.append(x)
        now = self.ring.offset
        if score := self.wake.feed(x):
            self.stats.wake_score = score
            self.hit = now
            self.notify("voice_step", "WAKE_CANDIDATE")
        self.detector.accept_waveform(x)
        active = self.detector.is_speech_detected()
        if active and not self.active:
            self.ring.pin(self.detector.current_segment.start)
        self.active = active
        if not self.detector.empty():
            raw = self.detector.front
            start = raw.start
            audio = np.asarray(raw.samples, dtype="f")
            self.detector.pop()
            end = start + len(audio)
            padded = self.ring.finish(start, audio)
            if (
                self.pending is not None
                and self.pending.start
                + len(self.pending.samples)
                + len(padded)
                - self.pending.start
                < 16 * RATE
            ):
                # Resume only inside a pending pause. Respect absolute positions,
                # removing overlap of pre/post-roll and accounting for silence.
                prev = self.pending
                left = start - min(3200, start)
                diff = left - prev.left - len(prev.samples)
                padded = np.concatenate(
                    (prev.samples, np.zeros(max(0, diff), "f"), padded[max(0, -diff) :])
                )
                start = prev.start
            self.pending = SimpleNamespace(
                samples=padded,
                start=start,
                end=end,
                left=max(0, start - 3200),
                hit=self.hit is not None
                and start - 1600 <= self.hit <= min(start + 2 * RATE, end + 2400),
            )
            duration = (end - start) / RATE
            pause = self.pause
            if self.adapt:
                if duration < 0.7:
                    pause = min(pause, 450)
                elif duration > 2:
                    pause = min(1500, max(900, pause))
            self.until = end + pause * 16
        if (
            self.pending
            and now >= self.until
            and (not active or now - self.pending.start > 16 * RATE)
        ):
            self.front = self.pending
            self.pending = None
            self.stats.start = self.front.start
            self.stats.end = self.front.end
            self.hit = None

    def empty(self):
        return self.front is None

    def pop(self):
        self.front = None
