"""Selection, signal checks and acoustic rescue independent of Vosk word scores."""

import re

import numpy as np
import psutil

from ..core import WAKE, clean
from .wake import confusable


def select(db, available, game=False):
    preference = db.get("stt_primary", "auto")
    mode = db.get("mode", "Сбалансированный")
    if not game and preference in available:
        return preference
    if game or mode in ("Экономичный", "Игровой"):
        order = ("vosk", "giga", "small")
    elif mode == "Максимальное качество":
        order = ("large-v3-turbo", "medium", "small", "giga", "vosk")
    else:
        tuned = db.get("stt_calibrated")
        if tuned in available:
            return tuned
        order = (
            ("giga", "vosk", "small")
            if psutil.virtual_memory().available > 2 * 1024**3
            else ("vosk", "giga")
        )
    return next(
        (k for k in order if k in available), available[0] if available else "vosk"
    )


def backup(db, available, primary):
    """One retry only. Do not cycle through every installed model on silence."""
    order = (db.get("stt_backup"), "vosk", "giga", "small", "medium", "large-v3-turbo")
    return next((key for key in order if key != primary and key in available), None)


def _fricative_tail(windows, level, active, threshold, floor):
    """Count quieter frames in a final sibilant already present inside Silero VAD."""
    end = np.flatnonzero(active)[-1] + 1
    # At least 59 strong frames exist. Search the last 120 ms for a
    # vowel-to-fricative transition. Leave 30 ms to verify the decay.
    if end + 9 > len(level):
        return 0
    left = end - 12
    frames = windows[left : end + 6]
    centered = frames - frames.mean(axis=1, keepdims=True)
    power = abs(np.fft.rfft(centered * np.hanning(160)))[:, 1:] ** 2 + 1e-15
    high = power[:, 29:].sum(axis=1) / power.sum(axis=1)  # >= 3 kHz
    low = np.flatnonzero(high[:12] < 0.5)
    if not low.size:
        return 0
    onset = low[-1] + 1
    if (
        not 3 <= onset <= 9
        or high[onset - 3 : onset].mean() > 0.3
        or level[left + onset - 3 : left + onset].max() < 3 * threshold
        or not active[left + onset : left + onset + 3].all()
    ):
        return 0

    # The first three loud consonant frames are the reference. Only
    # contiguous frames well above the noise floor can follow them.
    begin = onset + 3
    tail = power[begin:]
    flatness = np.exp(np.log(tail).mean(axis=1)) / tail.mean(axis=1)
    supported = (
        (level[left + begin : end + 6] > max(0.0015, 2 * floor, 0.75 * threshold))
        & (active[left + begin : end + 6] | (high[begin:] > 0.75))
        & (flatness > 0.03)
        & (flatness < 0.35)
        & (tail.max(axis=1) < 0.3 * tail.sum(axis=1))
    )
    stop = begin + int(np.logical_and.accumulate(supported).sum())
    weak = ~active[left + begin : left + stop]
    count = int(weak.sum())
    if stop < 12 or count < 3:
        return 0
    decay = level[left + stop : left + stop + 3]
    if decay.mean() > 0.9 * level[left + begin : left + stop][weak].mean():
        return 0

    # Broad hiss can have the same RMS and spectral flatness. Compare
    # normalized power in ten 500 Hz bands from 3 to 8 kHz across frames.
    bands = power[onset:stop, 29:79].reshape(stop - onset, 10, 5).sum(axis=2)
    bands /= bands.sum(axis=1, keepdims=True)
    anchor = bands[:3].mean(axis=0)
    continuation = bands[3:][weak].mean(axis=0)
    affinity = np.sqrt(anchor * continuation).sum()
    return min(6, count) if affinity >= 0.95 else 0


def voiced_frames(x, *, speaker_segment=False):
    """Conservative 10 ms activity count, excluding stationary floor and padding."""
    frames = len(x) // 160
    if not frames:
        return 0
    windows = x[: frames * 160].reshape(-1, 160)
    level = np.std(windows, axis=1)
    floor = np.percentile(level, 10)
    threshold = max(0.0015, level.max() * 0.035, floor * 1.5)
    active = level > threshold
    count = int(active.sum())
    if speaker_segment and 59 <= count < 65 and np.mean(abs(x) > 0.99) < 0.015:
        count += _fricative_tail(windows, level, active, threshold, floor)
    return count


def alternative(voice, key, x, mode, speaker_audio=None):
    raw = voice.pool.transcribe(key, x)
    x = x if speaker_audio is None else speaker_audio
    text = clean(raw)
    identify = mode != "wake_test" and (
        mode in ("probe", "enroll") or voice.db.get("verify", True)
    )
    frames = voiced_frames(
        x,
        speaker_segment=(
            identify
            and speaker_audio is not None
            and mode in ("once", "continuous")
            and bool(text)
        ),
    )
    result = {
        "backend": key,
        "text": text,
        "signal_ok": bool(frames >= 10 and np.mean(abs(x) > 0.99) < 0.015),
    }
    if identify:
        with voice.rec.guard:
            voice.rec.identify(x, result, enrollment=mode == "enroll", frames=frames)
    return result


def rescue(text):
    """A candidate may invite a request or a confirmation, never run an action."""
    if confusable(text) or WAKE.match(text):
        return None
    # This path is reached only with an independent personal acoustic hit.
    # An inserted consonant (Whisper: «акли, который час») is recoverable
    # only in a separated vocative before a nonempty request. Never make
    # this pattern a standalone alias in core.WAKE or remove any later word.
    return re.sub(
        r"^(?:(?:слушай|эй)[ ,]+)?"
        r"(?:(?:аке|оки|аки)\b[ ,.!?]*|ак[бвгджзклмнпрстфхцчшщ]и, +(?=\w))",
        "",
        clean(text),
        count=1,
    ).strip(" ,.!?")
