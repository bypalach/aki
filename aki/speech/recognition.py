"""Selection, signal checks and acoustic rescue independent of Vosk word scores."""

import re

import numpy as np
import psutil

from ..core import WAKE, clean
from .wake import confusable


def select(db, available, game=False):
    preference = db.get("stt_primary", "auto")
    mode = db.get("mode", "Сбалансированный")
    if game or mode in ("Экономичный", "Игровой"):
        order = ("vosk", "giga", "small")
    elif preference in available:
        return preference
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
        from ..profile import broadband_noise

        with voice.rec.guard:
            voice.rec.embed(x, result, frames=frames)
        result["broadband"] = broadband_noise(x)
    return result


def rescue(text):
    """A candidate may invite a request or a confirmation, never run an action."""
    if confusable(text) or WAKE.match(text):
        return None
    return re.sub(
        r"^(?:(?:слушай|эй)[ ,]+)?(?:аке|оки|аки)[ ,.!?]*\b", "", clean(text)
    ).strip(" ,.!?")
