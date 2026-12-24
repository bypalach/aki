"""Optional, causal front-end for the capture worker. Never runs in PortAudio callbacks."""

from collections import deque
from dataclasses import dataclass
from math import isfinite, log10, pi, tan
from threading import Lock

import numpy as np
import soxr

from .capture import FRAME, RATE
from .lab import dbfs, mono

# First-order Butterworth high-pass, bilinear transform, unity at Nyquist.
_K = tan(pi * 70 / RATE)
_A = (1 - _K) / (1 + _K)
_B = 1 / (1 + _K)
_POWERS = _A ** np.arange(1, FRAME + 1, dtype=np.float64)
_RAMP = np.arange(1, FRAME + 1, dtype=np.float32)
# Playback time is estimated on a blocking output stream. Allow an early echo
# when the driver overestimates output latency, and a delayed acoustic path.
_EARLY = round(0.096 * RATE)
_LATE = round(0.180 * RATE)


@dataclass
class FilterMetrics:
    rms_db: float = -120.0
    clipped: bool = False
    gain_db: float = 0.0
    echo_db: float = 0.0
    lag_ms: float | None = None


class PlaybackReference:
    """Last second of the actual Silero output, indexed by monotonic DAC time.

    The TTS writer and the capture worker own separate streams. Never feed a
    planned phrase, SAPI text, or microphone data into this reference.
    """

    def __init__(self):
        self._lock = Lock()
        self.clear()

    def clear(self):
        with self._lock:
            self._reset()

    def _reset(self):
        self._samples = np.empty(0, "f")
        self._rate = None
        self._until = self._due = 0.0
        self._converter = None

    def write(self, block, rate, due, *, last=False):
        """Call after a successful write. due is the first sample's DAC time."""
        if not (8000 <= rate <= 192000 and 0 < len(block) <= rate and isfinite(due)):
            self.clear()
            return
        x = mono(block)
        with self._lock:
            # Individual writes may unblock early or late. Preserve phase inside
            # each stream. A large timestamp discontinuity cannot be interpolated.
            if self._rate != rate or abs(due - self._due) > 0.080:
                self._reset()
                self._rate = rate
                self._due = self._until = due
                if rate != RATE:
                    self._converter = soxr.ResampleStream(rate, RATE, 1, quality="LQ")
            self._due += len(x) / rate
            if self._converter is not None:
                x = self._converter.resample_chunk(x, last=last)
            if len(x):
                # Replace, never mutate, so the reader can correlate outside the lock.
                self._samples = np.concatenate((self._samples, x))[-RATE:].copy()
                self._until += len(x) / RATE
            if last:
                self._rate = self._converter = None

    def window(self, stamp, n):
        """Return only complete candidate windows, and lag at the first offset."""
        with self._lock:
            samples, until = self._samples, self._until
        start = len(samples) + round((stamp - until) * RATE)
        left = max(0, start - _LATE)
        right = min(len(samples), start + n + _EARLY)
        if right - left < n:
            return None
        return samples[left:right], start - left

    def expire(self, stamp):
        # Preserve the acoustic tail, but do not retain a user's reply indefinitely.
        with self._lock:
            if len(self._samples) and stamp - self._until > 0.4:
                self._reset()


class FilterChain:
    """Per-input-stream filter state. Disabled options preserve raw samples."""

    def __init__(self, db, reference=None):
        self.highpass = db.get("highpass") is True
        self.noise = db.get("noise_gate") is True
        self.echo = db.get("echo_filter") is True
        self.reference = reference
        self.reset()

    def reset(self):
        self._prev_x = self._prev_y = 0.0
        self._gain = 1.0
        self._levels = deque(maxlen=30)
        self.metrics = FilterMetrics()

    def _highpass(self, x):
        # Vectorized recurrence y[n] = A*y[n-1] + B*(x[n]-x[n-1]).
        powers = _POWERS[: len(x)]
        diff = np.diff(x, prepend=self._prev_x)
        y = powers * (self._prev_y + _B * np.cumsum(diff / powers))
        self._prev_x, self._prev_y = float(x[-1]), float(y[-1])
        return y.astype("f")

    def _expander(self, x):
        level = float(np.sqrt(np.mean(x * x)))
        self._levels.append(level)
        target = 1.0
        if len(self._levels) >= 8:
            # Admit only a quiet, stable floor. A louder word opens immediately.
            levels = np.asarray(self._levels)
            floor = np.partition(levels, len(levels) // 5)[len(levels) // 5]
            if (
                0.00001 <= floor <= 0.04
                and np.count_nonzero(abs(levels - floor) < 0.12 * floor) >= 7
                and max(levels[-4:]) < 1.8 * floor
            ):
                target = min(1.0, max(0.5, 0.5 + (level / floor - 1.15) * 0.8))
        # Open within 2 ms, close smoothly over ~125 ms. No gain above unity.
        if target == self._gain:
            return x if target == 1 else x * target
        ramp = np.minimum(_RAMP[: len(x)] / (32 if target > self._gain else 2000), 1)
        gain = self._gain + (target - self._gain) * ramp
        self._gain = float(gain[-1])
        return x * gain

    def _subtract(self, x, stamp):
        """Estimate one delayed, scaled path. Abstain on weak or mixed evidence."""
        if len(x) != FRAME or self.reference is None:
            return x
        window = self.reference.window(stamp, len(x))
        if window is None:
            return x
        reference, lag = window
        centered = x - x.mean()
        power = float(centered @ centered)
        if power < len(x) * 1e-7:
            return x
        # Normalize every offset by its own energy, excluding silent candidates.
        products = np.correlate(reference, centered, "valid")
        cumulative = np.cumsum(np.r_[0, reference * reference], dtype=np.float64)
        energies = cumulative[len(x) :] - cumulative[: -len(x)]
        scores = abs(products) / np.sqrt(power * np.maximum(energies, len(x) * 1e-7))
        index = int(np.argmax(scores))
        if scores[index] < 0.80 or energies[index] < len(x) * 1e-7:
            return x
        scale = products[index] / energies[index]
        if not 0.005 <= abs(scale) <= 2:
            return x
        template = reference[index : index + len(x)]
        residual = x - scale * template
        # Avoid damaging the onset of a simultaneous human utterance. Reject
        # projection if it would increase energy in either half of this block.
        before = (x * x).reshape(2, -1).sum(axis=1)
        after = (residual * residual).reshape(2, -1).sum(axis=1)
        if np.any(after > before + 1e-9):
            return x
        self.metrics.lag_ms = (lag - index) * 1000 / RATE
        self.metrics.echo_db = dbfs(x) - dbfs(residual)
        return residual

    def process(self, x, stamp=None, speaking=False):
        """Process up to 32 ms mono 16 kHz. stamp is the first sample's ADC time."""
        x = np.asarray(x, dtype="f")
        if not (x.ndim == 1 and 0 < len(x) <= FRAME and np.isfinite(x).all()):
            raise ValueError("Нужен блок до 512 конечных отсчётов моносигнала.")
        self.metrics = FilterMetrics(
            rms_db=dbfs(x), clipped=bool(np.any(abs(x) >= 0.99))
        )
        y = x
        if (
            self.echo
            and self.reference is not None
            and stamp is not None
            and isfinite(stamp)
        ):
            if speaking:
                y = self._subtract(y, stamp)
            else:
                self.reference.expire(stamp)
        if self.highpass:
            y = self._highpass(y)
        if self.noise and not speaking:
            y = self._expander(y)
            self.metrics.gain_db = 20 * log10(self._gain)
        if y is x and not self.metrics.clipped:
            return x
        self.metrics.clipped |= bool(np.any(abs(y) > 1))
        return np.clip(y, -1, 1)
