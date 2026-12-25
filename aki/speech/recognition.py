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


def voiced_frames(x):
    """Conservative 10 ms activity count, excluding stationary floor and padding."""
    frames = len(x) // 160
    if not frames:
        return 0
    level = np.std(x[: frames * 160].reshape(-1, 160), axis=1)
    return int(
        np.sum(level > max(0.0015, level.max() * 0.035, np.percentile(level, 10) * 1.5))
    )


def alternative(voice, key, x, mode, speaker_audio=None):
    raw = voice.pool.transcribe(key, x)
    x = x if speaker_audio is None else speaker_audio
    frames = voiced_frames(x)
    result = {
        "backend": key,
        "text": clean(raw),
        "signal_ok": bool(frames >= 10 and np.mean(abs(x) > 0.99) < 0.015),
    }
    if mode != "wake_test" and (
        mode in ("probe", "enroll") or voice.db.get("verify", True)
    ):
        with voice.rec.guard:
            voice.rec.identify(x, result, enrollment=mode == "enroll", frames=frames)
    return result


def rescue(text):
    """A candidate may invite a request or a confirmation, never run an action."""
    if confusable(text) or WAKE.match(text):
        return None
    return re.sub(
        r"^(?:(?:слушай|эй)[ ,]+)?(?:аке|оки|аки)\b[ ,.!?]*", "", clean(text)
    ).strip(" ,.!?")
