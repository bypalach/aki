"""Short, explicitly selected test clips. No dispatcher and no audio logs."""

import math
import wave
from pathlib import Path
import numpy as np
import soxr


def mono(data):
    x = np.asarray(data)
    if x.dtype == np.int16:
        x = x.astype("f") / 32768
    elif x.dtype.kind != "f":
        raise ValueError("Нужен PCM16 или Float.")
    if not np.isfinite(x).all():
        raise ValueError("Повреждённый сигнал.")
    x = np.clip(x, -1, 1).astype("f", copy=False)
    if x.ndim == 1:
        return x
    if x.ndim != 2 or x.shape[1] not in (1, 2):
        raise ValueError("Нужен моно или стереосигнал.")
    if x.shape[1] == 1:
        return x[:, 0]
    # Dead or inverted channels must not cancel a working microphone.
    power = np.mean(x * x, axis=0)
    if min(power) < max(power) * 0.05 or x[:, 0] @ x[:, 1] < -0.5 * len(x) * math.sqrt(
        np.prod(power)
    ):
        return x[:, int(np.argmax(power))]
    return x.mean(axis=1)


def read_wav(path):
    with wave.open(str(path)) as f:
        rate, channels, n = f.getframerate(), f.getnchannels(), f.getnframes()
        if (
            f.getsampwidth() != 2
            or channels not in (1, 2)
            or not 8000 <= rate <= 96000
            or not 0 < n <= rate * 30
        ):
            raise ValueError(
                "Нужен WAV PCM16, моно или стерео, 8–96 кГц, до 30 секунд."
            )
        data = f.readframes(n)
        if len(data) != 2 * n * channels:
            raise ValueError("Неполный WAV.")
        x = mono(np.frombuffer(data, "<i2").reshape(-1, channels))
        return soxr.resample(x, rate, 16000), rate


def save_wav(path, x):
    with Path(path).open("xb") as out, wave.open(out, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(np.rint(np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def dbfs(x):
    return 10 * math.log10(max(1e-12, float(np.mean(x * x))))


def describe(x, rate):
    frames = np.array_split(x, max(1, len(x) // 512))
    floor = np.percentile([dbfs(b) for b in frames], 10)
    return f"{rate} Гц → 16000 Гц · {len(x) / 16000:.2f} с · RMS {dbfs(x):.1f} dBFS · фон (P10) {floor:.1f} dBFS · перегрузка {np.mean(abs(x) >= 0.99):.2%}"


def edits(a, b):
    costs = list(range(len(b) + 1))
    for i, u in enumerate(a, 1):
        new = [i]
        for j, v in enumerate(b, 1):
            new.append(min(costs[j] + 1, new[-1] + 1, costs[j - 1] + (u != v)))
        costs = new
    return costs[-1]


def metrics(rows):
    """Micro-averaged word and character error; latency includes failed reads."""
    from ..core import clean

    refs = [(clean(a), clean(b)) for a, b, _ in rows]
    result = {}
    for name, parts in (("wer", str.split), ("cer", list)):
        count = sum(len(parts(a)) for a, b in refs)
        result[name] = sum(edits(parts(a), parts(b)) for a, b in refs) / max(1, count)
    for p in (50, 95, 99):
        result[f"p{p}"] = float(np.percentile([ms for a, b, ms in rows], p))
    return result
