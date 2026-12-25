"""Local candidate evaluation from explicitly selected WAVs. No ASR or dispatch."""

import argparse
import json
import wave
from hashlib import sha256
from pathlib import Path

import numpy as np
import soxr

from aki.speech.capture import FRAME, RATE
from aki.speech.lab import mono, read_wav, wake_score
from aki.speech.wake import Detector, _prepare


def samples(folder):
    paths = sorted(
        p for p in folder.iterdir() if p.suffix.lower() == ".wav" and p.is_file()
    )
    if not paths:
        raise ValueError("Пустая выборка WAV.")
    return paths


def labelled(folder):
    for name, label in (("positive", True), ("negative", False)):
        for path in samples(folder / name):
            yield label, read_wav(path)[0]


def summary(scores, threshold):
    hits = sum(s >= threshold for s in scores[True])
    false = sum(s >= threshold for s in scores[False])
    n, m = len(scores[True]), len(scores[False])
    if not n or not m:
        raise ValueError("Нужны и обращения, и отрицательные примеры.")
    return {
        "positive": n,
        "negative": m,
        "hits": hits,
        "false": false,
        "recall": hits / n,
        "frr": (n - hits) / n,
        "far": false / m,
    }


def background(detector, paths):
    """Count candidates at the actual cooldown. Retain only the current input chunk."""
    seconds = 0.0
    count = 0
    for path in paths:
        detector.reset()
        with wave.open(str(path), "rb") as audio:
            rate, channels, left = (
                audio.getframerate(),
                audio.getnchannels(),
                audio.getnframes(),
            )
            if not (
                8000 <= rate <= 96000
                and channels in (1, 2)
                and audio.getsampwidth() == 2
                and left
            ):
                raise ValueError(
                    "Для фона нужен непустой WAV PCM16, моно или стерео, 8–96 кГц."
                )
            seconds += left / rate
            converter = (
                soxr.ResampleStream(rate, RATE, 1, quality="HQ")
                if rate != RATE
                else None
            )
            tail = np.empty(0, "f")
            while left:
                amount = min(rate, left)
                raw = audio.readframes(amount)
                if len(raw) != 2 * amount * channels:
                    raise ValueError("Неполный фоновый WAV.")
                left -= amount
                block = mono(np.frombuffer(raw, "<i2").reshape(-1, channels))
                if converter is not None:
                    block = converter.resample_chunk(block, last=not left)
                data = np.concatenate((tail, np.clip(block, -1, 1)))
                if not left:
                    data = np.pad(data, (0, -len(data) % FRAME))
                stop = len(data) - len(data) % FRAME
                for frame in data[:stop].reshape(-1, FRAME):
                    count += bool(detector.feed(frame))
                tail = data[stop:]
    if not seconds:
        raise ValueError("Нет фоновых записей.")
    return {"seconds": seconds, "candidates": count, "per_hour": count * 3600 / seconds}


def evaluate(enrollment, tuning, holdout, *, ambient=None):
    seen = set()

    def checked(x):
        fingerprint = sha256(np.ascontiguousarray(x, dtype="<f4")).digest()
        if fingerprint in seen:
            raise ValueError("Одна и та же запись встречается дважды.")
        seen.add(fingerprint)
        return x

    names = [checked(x) for x in enrollment]
    lengths, vectors, threshold = _prepare(names)

    def detector(sensitivity):
        d = Detector({})
        d._configure(
            {"wake_sensitivity": sensitivity}, lengths, vectors, round(threshold, 2)
        )
        return d

    probe = detector(50)
    probe.cooldown = 0  # Need the peak, including later, stronger matches.

    def measure(clips):
        scores = {False: [], True: []}
        for positive, x in clips:
            scores[positive].append(wake_score(probe, checked(x)))
        return scores

    train = measure(tuning)
    cutoffs = {s: detector(s).threshold for s in range(20, 81, 5)}
    rows = {s: summary(train, t) for s, t in cutoffs.items()}
    # Only consider reducing false accepts without losing any baseline hits.
    eligible = [s for s, r in rows.items() if r["hits"] >= rows[50]["hits"]]
    best = min(
        eligible, key=lambda s: (rows[s]["false"], -rows[s]["hits"], abs(50 - s))
    )
    test = measure(holdout)
    result = {
        "sensitivity": best,
        "threshold": cutoffs[best],
        "tuning": rows,
        "test_default": summary(test, cutoffs[50]),
        "test_selected": summary(test, cutoffs[best]),
    }
    if ambient is not None:
        result["background"] = background(detector(best), ambient)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--background",
        type=Path,
        help="Optional separate folder with approved background WAVs",
    )
    args = parser.parse_args()
    root = args.directory
    try:
        enrollment = samples(root / "enroll")
        if not 10 <= len(enrollment) <= 15:
            raise ValueError("Нужно 10–15 отдельных образцов имени.")
        result = evaluate(
            (read_wav(path)[0] for path in enrollment),
            labelled(root / "tune"),
            labelled(root / "test"),
            ambient=samples(args.background) if args.background else None,
        )
    except (ValueError, wave.Error) as exc:
        parser.error(str(exc))
    except (EOFError, OSError):
        parser.error("Проверьте папки и доступ к WAV.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
