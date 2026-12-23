"""Streaming, speaker-dependent wake candidates. Never an authorization check."""

import base64
import re

import numpy as np

KEY = "wake_templates_v1"
HOP = 256  # 16 ms at 16 kHz
WINDOW = np.hanning(2 * HOP).astype("f")
BANDS = 24
STEPS = 16
HISTORY = 80  # bounded even during continuous music
_PRE = 5
_CONFLICT = re.compile(
    r"^(?:(?:эй|слушай)\W+)?(?:маки|раки|таки|баки|знаки|собаки|хаки|какие|"
    r"подарки|активация|окей|паки|лаки|акина|каки|наки|акира)\b",
    re.IGNORECASE,
)


def confusable(text):
    """Veto an acoustic rescue if STT recognized a competing word."""
    return bool(_CONFLICT.match(text.strip()))


def _filters():
    hz = np.fft.rfftfreq(2 * HOP, 1 / 16000)
    edges = np.geomspace(790, 8200, BANDS + 2) - 700
    slopes = (hz[:, None] - edges[:-1]) / np.diff(edges)
    return np.maximum(0, np.minimum(slopes[:, :-1], 1 - slopes[:, 1:])).astype("f")


_FILTERS = _filters()


def _frames(x):
    """Energy and compressed mel amplitudes, invariant to constant input gain."""
    frames = np.lib.stride_tricks.sliding_window_view(x, HOP * 2)[::HOP]
    windowed = frames * WINDOW
    rms = np.sqrt(np.mean(windowed**2, axis=1))
    fft = np.abs(np.fft.rfft(windowed, axis=1))
    mel = np.einsum("ij,jk->ik", fft**2, _FILTERS)
    return rms, np.power(mel, 0.28).astype("f")


def _shape(mel):
    # Remove constant spectral background across the word and weight both
    # syllables. Normalize the entire contour, retaining the /k/ closure.
    shape = mel - mel.mean(axis=-2, keepdims=True)
    shape /= np.maximum(np.linalg.norm(shape, axis=(-2, -1), keepdims=True), 1e-8)
    return shape


def _grid(length):
    return np.rint(np.linspace(0, length - 1, STEPS)).astype(int)


def _warps(length):
    # A command spoken in one breath often shortens the first vowel.
    t = np.linspace(0, 1, STEPS)
    offsets = np.array([0.0, -0.07, -0.12])[:, None]
    t = t + offsets * np.sin(np.pi * t)
    return np.rint(t * (length - 1)).astype(int)


_WARPS = {n: _warps(n) for n in range(8, HISTORY)}


def _onset(mel):
    # Preserve spectral colour of the initial vowel. The time-centred
    # contour alone can confuse a similar rhythm, e.g. «окей».
    v = mel[:2].mean(axis=0)
    v -= v.mean()
    return v / max(float(np.linalg.norm(v)), 1e-8)


def _template(clip):
    x = np.asarray(clip, dtype="f")
    if (
        x.ndim != 1
        or not 2048 <= len(x) <= 16000 * 15
        or not np.isfinite(x).all()
        or np.mean(np.abs(x) >= 0.99) > 0.01
    ):
        raise ValueError("Нужна одна чистая запись имени без перегрузки.")
    rms, mel = _frames(np.pad(x, (HOP, HOP)))
    peak = rms.max()
    voiced = np.flatnonzero(rms > peak * 0.13)
    if peak < 0.001 or len(voiced) < 6:
        raise ValueError("Имя слышно слишком тихо.")
    i, j = voiced[0], voiced[-1]
    n = int(j - i + 1)
    if not 9 <= n <= 58 or rms[i + 2 : j - 1].min() > peak * 0.46:
        raise ValueError("Скажите отдельно «Аки», без других слов или шума.")
    onset = np.flatnonzero(rms > peak * 0.35)[0]
    return n, np.vstack((_onset(mel[onset:]), _shape(mel[i + _grid(n)])))


def _prepare(clips):
    if not 10 <= len(clips) <= 15:
        raise ValueError("Нужно 10–15 отдельных образцов имени.")
    items = []
    for index, clip in enumerate(clips, 1):
        try:
            items.append(_template(clip))
        except ValueError as exc:
            raise ValueError(f"Образец №{index}. {exc}") from exc
    lengths, vectors = zip(*items)
    vectors = np.stack(vectors)
    # Leave-one-out. Require support from at least two other examples and
    # exclude anomalous recordings before selecting the decision boundary.
    sim = np.einsum("ijk,ljk->il", vectors[:, 1:], vectors[:, 1:])
    np.fill_diagonal(sim, -1)
    scores = np.sort(sim, axis=1)[:, -2]
    good = scores >= 0.48
    if good.sum() < 7:
        raise ValueError("Образцы сильно различаются. Повторите в тихой комнате.")
    threshold = float(np.clip(np.quantile(scores[good], 0.25) - 0.05, 0.64, 0.83))
    return np.asarray(lengths)[good], vectors[good], threshold


def calibrate(db, clips):
    """Store encrypted features only. On any error retain the old calibration."""
    lengths, vectors, threshold = _prepare(clips)
    import win32crypt

    payload = (
        bytes([len(lengths), round(threshold * 100), *map(int, lengths)])
        + vectors.astype("<f4").tobytes()
    )
    encrypted = win32crypt.CryptProtectData(payload, "AKI wake", None, None, None, 1)
    db.set(KEY, base64.b64encode(encrypted).decode("ascii"))
    return round(threshold, 2)


def clear(db):
    db.set(KEY, None)


def _load(token):
    import win32crypt

    if not isinstance(token, str) or not 8 <= len(token) < 65536:
        raise ValueError("Размер профиля")
    try:
        data = win32crypt.CryptUnprotectData(
            base64.b64decode(token, validate=True), None, None, None, 1
        )[1]
    except getattr(win32crypt, "error", OSError) as exc:
        raise ValueError("Ошибка доступа к профилю") from exc
    count, threshold = data[:2]
    lengths = np.frombuffer(data, dtype="u1", count=count, offset=2).astype(int)
    vectors = np.frombuffer(data, dtype="<f4", offset=2 + count).reshape(
        count, STEPS + 1, BANDS
    )
    if (
        not 7 <= count <= 15
        or not 64 <= threshold <= 83
        or not np.all((9 <= lengths) & (lengths <= 58))
        or not np.isfinite(vectors).all()
        or np.max(abs(vectors)) > 1
    ):
        raise ValueError("Профиль повреждён")
    return lengths, vectors, threshold / 100


def _setting(db, key, default, lo, hi):
    value = db.get(key, default)
    return value if type(value) is int and lo <= value <= hi else default


class Detector:
    """Per-capture instance. feed() accepts one mono 512-sample block."""

    def __init__(self, db):
        self.enabled = False
        self.error = ""
        self.threshold = 1.0
        self.reset()
        try:
            token = db.get(KEY)
            if token:
                self._configure(db, *_load(token))
        except (ImportError, OSError, ValueError):
            # DPAPI returns platform-specific exceptions. Keep fallback STT
            # available and keep native details out of diagnostics.
            self.error = "Не удалось открыть образцы имени. Повторите настройку."

    def _configure(self, db, lengths, vectors, threshold):
        self.templates = vectors[:, 1:]
        self.vowels = vectors[:, 0]
        initial = self.vowels @ self.vowels.T
        np.fill_diagonal(initial, -1)
        scores = np.sort(initial, axis=1)[:, -2]
        self.min_vowel = float(np.clip(np.quantile(scores, 0.25) - 0.08, 0.58, 0.90))
        sensitivity = _setting(db, "wake_sensitivity", 50, 0, 100)
        self.threshold = max(0.59, threshold + (50 - sensitivity) * 0.0016)
        self.cooldown = _setting(db, "wake_cooldown_ms", 1200, 300, 5000) * 16
        self.min_length = max(8, int(min(lengths) * 0.68))
        self.max_length = min(HISTORY - _PRE - 2, int(max(lengths) * 1.35))
        self.enabled = True

    def reset(self):
        self.tail = np.zeros(HOP, "f")
        self.rms = np.zeros(HISTORY, "f")
        self.features = np.zeros((HISTORY, BANDS), "f")
        self.last_score = 0.0
        self.wait = 0

    def feed(self, x):
        if not self.enabled:
            return 0.0
        x = np.asarray(x, dtype="f")
        if x.shape != (2 * HOP,) or not np.isfinite(x).all():
            self.reset()
            return 0.0
        rms, features = _frames(np.concatenate((self.tail, x)))
        self.tail[:] = x[-HOP:]
        self.features[:-2] = self.features[2:]
        self.features[-2:] = features
        self.rms[:-2] = self.rms[2:]
        self.rms[-2:] = rms
        self.last_score = 0.0
        if self.wait:
            self.wait = max(0, self.wait - len(x))
            return 0.0
        if rms.max() < 0.0003:
            return 0.0
        self.last_score = max(self._score(HISTORY - 1), self._score(HISTORY))
        if self.last_score >= self.threshold:
            self.wait = self.cooldown
            return self.last_score
        return 0.0

    def _score(self, end):
        """Test every plausible onset, without waiting for a speech endpoint."""
        e = self.rms[end - self.max_length : end]
        peak = np.maximum.accumulate(e[::-1])[::-1]
        # The first vowel must follow a low-energy interval. This prevents
        # matching just the suffix of a longer word such as «собаки».
        candidates = np.flatnonzero(
            (e > peak * 0.13) & (peak > 0.001) & (e[-1] > 0.10 * peak)
        )
        best = 0.0
        for offset in candidates:
            length = len(e) - offset
            if length < self.min_length:
                break
            start = end - length
            if self.rms[start - _PRE : start].max() > 0.13 * peak[offset]:
                continue
            if self.rms[start - _PRE : start - 1].max() > 0.065 * peak[offset]:
                continue
            if self.rms[start : start + 2].max() < 0.28 * peak[offset]:
                continue
            if np.min(e[offset + 2 : -2]) > peak[offset] * 0.46:
                continue
            onset = start + np.argmax(e[offset:] > peak[offset] * 0.35)
            vowel = _onset(self.features[onset:end])
            matching = self.vowels @ vowel >= self.min_vowel
            if matching.sum() < 2:
                continue
            vector = _shape(self.features[start + _WARPS[length]])
            scores = np.einsum("ijk,ljk->li", self.templates[matching], vector)
            best = max(best, float(np.partition(scores, -2)[:, -2].max()))
        return min(1.0, best)
