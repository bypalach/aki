"""Local, opt-in calibration. Keep samples in memory for this session only."""

from time import perf_counter

import numpy as np
import soxr

from ..audio_status import audio_session
from .lab import mono, metrics

NAME_PROMPTS = (
    "обычно",
    "чуть быстрее",
    "медленно",
    "тихо",
    "с вопросом",
    "обычно",
    "тихо",
    "быстро",
    "с удивлением",
    "обычно",
)
TRAIN = (
    "который час",
    "открой Дискорд",
    "запусти Steam",
    "покажи рабочий стол",
    "установи громкость на тридцать пять процентов",
    "сколько будет два плюс семь",
    "открой браузер",
    "Аки включи музыку",
    "какая сегодня дата",
    "можешь пожалуйста открыть мне браузер",
    "найди видео про горы",
    "поставь таймер на пять минут",
    "Аки открой YouTube",
    "слушай Аки подскажи сколько сейчас времени",
    "не закрывай Дискорд",
)
HOLDOUT = (
    "Аки который час",
    "можешь запустить Дискорд",
    "не открывай браузер",
    "скажи какое сегодня число",
)


@audio_session()
def record_clip(voice, seconds, cancel):
    """One explicit fixed-duration sample. Reject gaps rather than training on them."""
    import sounddevice as sd
    from ..voice import selected_device, input_stream, read_input

    if (
        not 1 <= seconds <= 12
        or voice.playing.is_set()
        or (voice.capture and voice.capture.is_alive())
    ):
        raise ValueError("Остановите озвучку и основной микрофон.")
    if cancel.is_set():
        raise InterruptedError()
    device, rate = selected_device(voice.db, sd, "input")
    block = round(rate * 0.032)
    pieces = []
    with input_stream(sd, device, rate, block) as stream:
        for _ in range(round(rate * seconds / block)):
            if cancel.is_set() or voice.playing.is_set():
                raise InterruptedError("Запись остановлена.")
            data, gap = read_input(stream, block)
            if gap:
                voice.stats.lost += 1
                raise ValueError("Есть пропуск аудио. Повторите запись.")
            pieces.append(mono(data).copy())
    return soxr.resample(np.concatenate(pieces), rate, 16000), rate


def compare_set(pool, clips, cancel):
    if len(clips) != len(TRAIN) + len(HOLDOUT):
        raise ValueError("Нужны все обучающие и контрольные фразы.")
    scores = {}
    for key in pool.available():
        rows = []
        try:
            if cancel.is_set():
                raise InterruptedError()
            pool.warmup(key)
            for text, x in zip(TRAIN + HOLDOUT, clips):
                if cancel.is_set():
                    raise InterruptedError()
                start = perf_counter()
                predicted = pool.transcribe(key, x)
                rows.append((text, predicted, 1000 * (perf_counter() - start)))
            scores[key] = (metrics(rows[: len(TRAIN)]), metrics(rows[len(TRAIN) :]))
        except InterruptedError:
            raise
        except Exception as exc:
            scores[key] = type(exc).__name__
        finally:
            pool.unload()
    # Holdout never enters ranking. Penalize excessive response latency.
    valid = {
        k: v[0] for k, v in scores.items() if isinstance(v, tuple) and v[0]["wer"] < 1
    }
    best = min(
        valid,
        key=lambda k: valid[k]["wer"] + 0.1 * max(0, valid[k]["p50"] / 800 - 1),
        default=None,
    )
    return best, scores
