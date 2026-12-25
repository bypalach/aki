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


def boundaries(detector, x):
    """Return Silero sample offsets relative to this clip, excluding flush padding."""
    detector.reset()
    out = []
    for block in np.pad(x, (0, (-len(x)) % 512 + 16 * 512)).reshape(-1, 512):
        detector.accept_waveform(block)
        while not detector.empty():
            segment = detector.front
            start = max(0, int(segment.start))
            end = min(len(x), start + len(segment.samples))
            if end > start:
                out.append((start, end))
            detector.pop()
    return out


def wake_score(detector, x):
    detector.reset()
    score = 0.0
    if detector.enabled:
        for frame in np.pad(x, (0, (-len(x)) % 512)).reshape(-1, 512):
            detector.feed(frame)
            score = max(score, detector.last_score)
    return score


def _vram():
    import os
    import subprocess

    exe = (
        Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/nvidia-smi.exe"
        if os.name == "nt"
        else Path("/usr/bin/nvidia-smi")
    )
    if exe.is_file():
        try:
            raw = subprocess.check_output(
                [
                    str(exe),
                    "--query-compute-apps=pid,used_memory",
                    "--format=csv,noheader,nounits",
                ],
                timeout=2,
                creationflags=0x08000000 if os.name == "nt" else 0,
                stderr=subprocess.DEVNULL,
            )
            values = [
                int(mem)
                for pid, mem in (row.split(b",") for row in raw.splitlines())
                if int(pid) == os.getpid()
            ]
            if values:
                return f"{sum(values)} МиБ"
        except (ValueError, OSError, subprocess.SubprocessError):
            return "нет данных"
    return "нет данных"


def compare(voice, engine, x, rate, cancel):
    """Non-dispatching diagnostics; input is already mono 16 kHz."""
    from time import perf_counter

    import psutil

    from ..core import activate, clean
    from ..voice import vad
    from . import wake
    from .corrections import resolve, split_wake
    from .recognition import voiced_frames

    lines = [describe(x, rate)]
    start = perf_counter()
    try:
        spans = boundaries(
            vad(voice.root, 330, minimum=voice.db.get("min_voice_ms", 160)), x
        )
        summary = ", ".join(f"{s / 16000:.2f}–{e / 16000:.2f}" for s, e in spans)
        lines.append(
            f"Silero · {summary + ' с' if spans else 'речь не найдена'} · {(perf_counter() - start) * 1000:.0f} мс"
        )
    except (ValueError, RuntimeError, OSError, ImportError) as exc:
        lines.append(f"Silero недоступен · {type(exc).__name__}")
    start = perf_counter()
    detector = wake.Detector(voice.db)
    score = wake_score(detector, x)
    if detector.enabled:
        lines.append(
            f"Имя · {'кандидат' if score >= detector.threshold else 'нет'} {score:.3f} / {detector.threshold:.3f} · {(perf_counter() - start) * 1000:.0f} мс"
        )
    else:
        lines.append(detector.error or "Имя без калибровки")
    if voiced_frames(x) < 10:
        lines.append("Недостаточно речевого сигнала. Распознавание пропущено.")
        return "\n".join(lines)
    process = psutil.Process()
    available = voice.pool.available()
    if not available:
        lines.append("Нет установленных движков распознавания.")
    try:
        for key in available:
            if cancel.is_set():
                raise InterruptedError()
            process.cpu_percent()
            start = perf_counter()
            try:
                text = voice.pool.transcribe(key, x)
            except InterruptedError:
                raise
            except Exception as exc:  # noqa: BLE001 - native failures can include private paths
                lines.append(f"{key} · ошибка {type(exc).__name__}")
                continue
            ms = 1000 * (perf_counter() - start)
            cpu = process.cpu_percent()
            rss = process.memory_info().rss / 2**20
            normalized = clean(activate(split_wake(text), True))
            try:
                normalized = resolve(voice.db, normalized) or normalized
            except ValueError:
                lines.append("Проверьте персональный словарь.")
            skill, _ = engine.match(normalized)
            reason = skill.name if skill else "нет совпадения"
            if not normalized:
                reason = "нет команды" if text else "нет текста"
            lines.append(
                f"{key} · {ms:.0f} мс с загрузкой · RTF {ms * 16 / len(x):.2f} · CPU {cpu:.0f}% · RAM {rss:.0f} МиБ · VRAM {_vram()}\n{text or 'пусто'} → {normalized or '—'} · {reason}"
            )
    finally:
        voice.pool.unload()
    return "\n".join(lines)
