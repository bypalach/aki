"""Silero boundaries in sample time, with streaming acoustic candidates."""

from dataclasses import dataclass

import numpy as np

from .capture import RATE, Ring
from .wake import Detector

_WAKE_WAIT = 450 * 16
_ONSET_LAG = 800 * 16
_LIMIT = 16 * RATE


@dataclass
class Segment:
    samples: np.ndarray
    start: int
    end: int
    left: int
    hit: bool
    only_wake: bool = False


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
        self.suppress = False
        self.clear()

    def clear(self):
        self.ring.clear()
        self.wake.reset()
        self.hit = self.snapshot = None
        self.front = self.pending = None
        self.until = 0
        self.active = False
        self.stats.wake_score = 0.0

    def reset(self):
        self.detector.reset()
        self.clear()

    def _publish(self, segment):
        self.front = segment
        self.stats.start = segment.start
        self.stats.end = segment.end

    def _boundary(self):
        raw = self.detector.front
        start = raw.start
        audio = np.asarray(raw.samples, dtype="f").copy()
        self.detector.pop()
        end = start + len(audio)
        self.ring.pin(start)
        prefix_start, prefix = self.ring.prefix
        left = (
            start - len(prefix)
            if start == prefix_start
            else max(0, self.ring.used, start - 3200)
        )
        padded = self.ring.finish(start, audio)
        # Silero can omit a short standalone name before the command.
        hit = self.hit is not None and start - _ONSET_LAG <= self.hit <= min(
            start + 2 * RATE, end + 2400
        )
        if self.hit is not None and self.hit <= end + 2400:
            self.hit = self.snapshot = None
        prev = self.pending
        if prev is not None:
            if start > self.until or left + len(padded) - prev.left > _LIMIT or hit:
                # Keep both segments. The new one retains its own deadline.
                self._publish(prev)
            else:
                diff = left - prev.left - len(prev.samples)
                padded = np.concatenate(
                    (prev.samples, np.zeros(max(0, diff), "f"), padded[max(0, -diff) :])
                )
                start, left, hit = prev.start, prev.left, prev.hit
        self.pending = Segment(padded, start, end, left, hit)
        duration = (end - start) / RATE
        pause = self.pause
        if self.adapt:
            if duration < 0.7:
                pause = min(pause, 450)
            elif duration > 2:
                pause = min(1500, max(900, pause))
        self.until = end + pause * 16

    def _isolated(self, now):
        """Recover a short word missed by Silero. Never issue this as command audio."""
        if self.hit is None or now - self.hit < _WAKE_WAIT or self.active:
            return
        if self.pending is not None or self.front is not None:
            return
        if self.snapshot is None:
            # Continued speech gave Silero extra time to confirm its onset.
            if now - self.hit > _ONSET_LAG:
                self.hit = None
            return
        # A delayed VAD start or further audible speech must not be cut off.
        quiet = self.ring.window(now - 3200, now)
        level = np.sqrt(np.mean(quiet**2))
        if level <= max(0.002, 0.10 * np.max(np.abs(self.snapshot))):
            left = self.hit - len(self.snapshot)
            audio = np.concatenate(
                (self.snapshot, self.ring.window(self.hit, self.hit + 1600))
            )
            self._publish(Segment(audio, left, self.hit, left, True, only_wake=True))
            self.ring.used = left + len(audio)
            self.hit = None
        self.snapshot = None

    def accept_waveform(self, x):
        self.ring.append(x)
        now = self.ring.offset
        if self.suppress:
            self.hit = self.snapshot = None
        elif score := self.wake.feed(x):
            self.stats.wake_score = score
            self.hit = now
            self.snapshot = self.ring.window(
                max(self.ring.used, now - RATE), now
            ).copy()
            self.notify("voice_step", "WAKE_CANDIDATE")
        self.detector.accept_waveform(x)
        active = self.detector.is_speech_detected()
        if active and not self.active:
            start = self.detector.current_segment.start
            self.ring.pin(start)
            # Include the name and following syllables if Silero starts late.
            # Never reattach samples consumed by an earlier utterance.
            if self.hit is not None and start - _ONSET_LAG <= self.hit < start:
                left = max(self.ring.used, self.hit - RATE)
                self.ring.prefix = (start, self.ring.window(left, start))
        self.active = active
        if not self.detector.empty():
            self._boundary()
        if (
            self.front is None
            and self.pending
            and now >= self.until
            and (not active or now - self.pending.start > _LIMIT)
        ):
            self._publish(self.pending)
            self.pending = None
        self._isolated(now)

    def empty(self):
        return self.front is None

    def pop(self):
        self.front = None
