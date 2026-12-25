"""Local, opt-in calibration. Keep samples in memory for this session only."""

from itertools import pairwise
from time import perf_counter

import numpy as np
import soxr

from ..audio_status import audio_session
from . import lab, wake
from .lab import metrics, mono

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
def record_clip(voice, seconds, cancel, started=None):
    """One explicit fixed-duration sample. Reject gaps rather than training on them."""
    import sounddevice as sd

    from ..voice import input_stream, read_input, selected_device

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
        if cancel.is_set() or voice.playing.is_set():
            raise InterruptedError("Запись остановлена.")
        if started:
            started(rate)
        for _ in range((rate * seconds + block - 1) // block):
            if cancel.is_set() or voice.playing.is_set():
                raise InterruptedError("Запись остановлена.")
            data, gap = read_input(stream, block)
            if cancel.is_set() or voice.playing.is_set():
                raise InterruptedError("Запись остановлена.")
            if gap:
                voice.stats.lost += 1
                raise ValueError("Есть пропуск аудио. Повторите запись.")
            pieces.append(mono(data).copy())
    return soxr.resample(np.concatenate(pieces)[: rate * seconds], rate, 16000), rate


def check(cancel):
    if cancel.is_set():
        raise InterruptedError("Сравнение остановлено.")


def _evaluate(pool, key, texts, clips, cancel):
    rows = []
    for text, x in zip(texts, clips, strict=True):
        check(cancel)
        start = perf_counter()
        predicted = pool.transcribe(key, x)
        rows.append((text, predicted, 1000 * (perf_counter() - start)))
    check(cancel)
    result = metrics(rows)
    result["rtf"] = sum(r[2] for r in rows) * 16 / max(1, sum(map(len, clips)))
    return result


def rank(scores):
    """Only tuning data count. Penalize excessive response latency."""

    def cost(key):
        train = scores[key][0]
        return (train["wer"] + 0.1 * max(0, train["p50"] / 800 - 1), train["p50"])

    return sorted(
        (k for k, v in scores.items() if isinstance(v, tuple) and v[0]["wer"] < 1),
        key=cost,
    )


def compare_set(pool, clips, cancel, progress=None):
    if len(clips) != len(TRAIN) + len(HOLDOUT):
        raise ValueError("Нужны все обучающие и контрольные фразы.")
    scores = {}
    for key in pool.available():
        check(cancel)
        if progress:
            progress(
                f"Сравниваю {key} · {len(TRAIN)} фраз и {len(HOLDOUT)} контрольных"
            )
        try:
            started = perf_counter()
            pool.warmup(key)
            warm_ms = 1000 * (perf_counter() - started)
            train = _evaluate(pool, key, TRAIN, clips[: len(TRAIN)], cancel)
            train["warm_ms"] = warm_ms
            try:
                test = _evaluate(pool, key, HOLDOUT, clips[len(TRAIN) :], cancel)
            except InterruptedError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate optional native recognizers
                # Do not silently bias selection by excluding a failed holdout.
                test = {"error": type(exc).__name__}
            scores[key] = (train, test)
        except InterruptedError:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate optional native recognizers
            scores[key] = type(exc).__name__
        finally:
            pool.unload()
    order = rank(scores)
    return order[0] if order else None, scores


def _processed(clips, settings):
    from .filters import FilterChain

    chain = FilterChain(settings)
    if not (chain.noise or chain.highpass):
        return clips

    def process(x):
        chain.reset()
        return np.concatenate(
            [chain.process(x[i : i + 512]) for i in range(0, len(x), 512)]
        )

    return [process(x) for x in clips]


def _measure_vad(root, clips, minimum, cancel):
    from ..voice import vad

    detector = vad(root, 330, minimum=minimum)
    rows = []
    for clip in clips:
        check(cancel)
        rows.append(lab.boundaries(detector, clip))
    return rows


def _loss(rows):
    # Background first, followed by isolated names and continuous sentences.
    return (bool(rows[0]), sum(not r for r in rows[1:]))


def pause_ms(rows):
    gaps = [(b[0] - a[1]) / 16 for spans in rows for a, b in pairwise(spans)]
    if not gaps:
        return 650
    # Allow enough time to detect the restart, including VAD look-ahead.
    return int(np.clip(np.ceil((np.percentile(gaps, 95) + 200) / 50) * 50, 500, 1500))


def _front_end(root, db, noise, names, clips, cancel):
    """Tune exclusively on ambient, standalone names and training sentences."""
    from .lab import dbfs

    current = {k: db.get(k, False) is True for k in ("highpass", "noise_gate")}
    raw = [noise, *names, *clips[: len(TRAIN)]]
    train = _processed(raw, current)
    changes, lines = {}, []
    try:
        rows = _measure_vad(root, train, 160, cancel)
        if not current["highpass"] and dbfs(noise) > -80:
            trial = _processed(raw, dict(current, highpass=True))
            gain = dbfs(train[0]) - dbfs(trial[0])
            speech_loss = np.median(
                [dbfs(x) - dbfs(y) for x, y in zip(train[1:], trial[1:])]
            )
            if gain - speech_loss >= 3:
                candidate = _measure_vad(root, trial, 160, cancel)
                if _loss(candidate) <= _loss(rows):
                    changes["highpass"] = True
                    train, rows = trial, candidate
                    lines.append(
                        f"Фильтр 70 Гц · выигрыш по отношению уровня фраз к фону {gain - speech_loss:.1f} дБ"
                    )
        minimum = 160
        for value in (100, 240):
            if _loss(rows) == (False, 0):
                break
            candidate = _measure_vad(root, train, value, cancel)
            if _loss(candidate) < _loss(rows):
                minimum, rows = value, candidate
    except InterruptedError:
        raise
    except (ValueError, ImportError, OSError, RuntimeError) as exc:
        # STT and wake enrollment remain available even without Silero.
        lines.append(f"Нет измерений Silero · {type(exc).__name__}")
        rows = None
    test = _processed(clips[len(TRAIN) :], dict(current, **changes))
    if rows is not None:
        phrases = rows[1 + len(names) :]
        count = sum(map(bool, phrases))
        lines.append(
            f"Silero · фразы {count}/{len(phrases)}, имя {sum(map(bool, rows[1 : 1 + len(names)]))}/{len(names)}, речь на фоне {'есть' if rows[0] else 'нет'}"
        )
        if count >= len(TRAIN) * 0.8 and not rows[0]:
            changes.update(min_voice_ms=minimum, command_pause_ms=pause_ms(phrases))
            try:
                observed = _measure_vad(root, test, minimum, cancel)
                lines.append(
                    f"Silero · контроль {sum(map(bool, observed))}/{len(test)}"
                )
            except InterruptedError:
                raise
            except (ValueError, ImportError, OSError, RuntimeError) as exc:
                lines.append(f"Контроль Silero недоступен · {type(exc).__name__}")
    return train[1 : 1 + len(names)], train[1 + len(names) :] + test, changes, lines


def _wake_tune(names, clips, cancel):
    lengths, vectors, threshold = wake._prepare(names)
    detector = wake.Detector({})
    detector._configure({}, lengths, vectors, round(threshold, 2))
    # Find each maximum without suppressing later matches through cooldown.
    detector.cooldown = 0

    def peaks(samples):
        scores = []
        for x in samples:
            check(cancel)
            scores.append(lab.wake_score(detector, x))
        return np.array(scores)

    values = peaks(clips[: len(TRAIN)])
    positives = np.array(["аки" in text.lower().split() for text in TRAIN])

    def cutoff(s):
        return max(0.59, detector.threshold + (50 - s) * 0.0016)

    def loss(s):
        hit = values >= cutoff(s)
        return (sum(hit & ~positives), sum(~hit & positives), abs(50 - s))

    sensitivity = min(range(20, 81, 5), key=loss)
    test = peaks(clips[len(TRAIN) :]) >= cutoff(sensitivity)
    expected = np.array(["аки" in text.lower().split() for text in HOLDOUT])
    return (
        sensitivity,
        f"Имя · порог {cutoff(sensitivity):.3f} · контроль {sum(test & expected)}/{sum(expected)}, ложные {sum(test & ~expected)}/{sum(~expected)}",
    )


def _cpu_trial(pool, key, clips, cancel, scores, settings, lines, progress):
    """Try one alternative thread count on the winning CPU Whisper only."""
    import psutil

    if key not in ("small", "medium", "large-v3-turbo"):
        return
    backend = pool.backends[key]
    if backend.device != "cpu":
        return
    current = backend.db.get("stt_threads", 2)
    if type(current) is not int or not 1 <= current <= 8:
        return
    cores = psutil.cpu_count(logical=False) or psutil.cpu_count() or 1
    target = min(cores, 4 if current <= 2 else 2)
    if target == current:
        return
    if progress:
        progress(f"Измеряю скорость {key} на CPU · потоков {target}")
    # The normal pool has already unloaded its models. Keep cancellation
    # routed to this backend and restore its read-only settings on all exits.
    with pool.lock:
        original = backend.db
        backend.db = {
            "stt_threads": target,
            "stt_device": "cpu",
            "stt_beam": original.get("stt_beam", 1),
        }
        try:
            check(cancel)
            start = perf_counter()
            pool.warmup(key)
            warm_ms = 1000 * (perf_counter() - start)
            trial = _evaluate(pool, key, TRAIN, clips[: len(TRAIN)], cancel)
            trial["warm_ms"] = warm_ms
            initial = scores[key][0]
            lines.append(
                f"{key} · потоки {current} → {target}, P50 {initial['p50']:.0f} → {trial['p50']:.0f} мс, WER {initial['wer']:.1%} → {trial['wer']:.1%}"
            )
            if (
                trial["wer"] <= initial["wer"]
                and trial["cer"] <= initial["cer"]
                and trial["p50"] <= initial["p50"] * 0.90
            ):
                settings["stt_threads"] = target
                try:
                    test = _evaluate(pool, key, HOLDOUT, clips[len(TRAIN) :], cancel)
                except InterruptedError:
                    raise
                except (
                    RuntimeError,
                    ValueError,
                    MemoryError,
                    OSError,
                    ImportError,
                ) as exc:
                    test = {"error": type(exc).__name__}
                scores[key] = (trial, test)
        except InterruptedError:
            raise
        except (RuntimeError, ValueError, MemoryError, OSError, ImportError) as exc:
            lines.append(f"Подбор потоков недоступен · {type(exc).__name__}")
        finally:
            backend.db = original
            pool.unload()


def recommend(pool, db, noise, names, clips, cancel, progress=None):
    if len(names) != 10 or len(clips) != len(TRAIN) + len(HOLDOUT):
        raise ValueError("Завершите запись всех образцов.")
    samples, processed, settings, lines = _front_end(
        pool.root, db, noise, names, clips, cancel
    )
    try:
        sensitivity, wake_line = _wake_tune(samples, processed, cancel)
    except ValueError as exc:
        lines.append(f"Имя · {exc}")
        samples = []
    else:
        settings["wake_sensitivity"] = sensitivity
        lines.append(wake_line)
    best, scores = compare_set(pool, processed, cancel, progress)
    order = rank(scores)
    if best:
        _cpu_trial(pool, best, processed, cancel, scores, settings, lines, progress)
        settings.update(
            stt_primary="auto",
            stt_calibrated=best,
            stt_backup=order[1] if len(order) > 1 else "auto",
        )
    return settings, scores, lines, samples
