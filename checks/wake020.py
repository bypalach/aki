"""Independent acoustic only smoke test. Requires eSpeak NG with Russian voices."""

import argparse
import io
import subprocess
import time
import wave

import numpy as np

from aki.speech.wake import Detector, _prepare

POSITIVE = [
    "Аки",
    "Аки?",
    "Эй, Аки",
    "Слушай, Аки",
    "Аки, открой Дискорд",
    "Аки который час",
    "Аки, можешь кое-что сделать?",
    "Акиоткройдискорд",
    "Акикоторыйчас",
    "Акивключимузыку",
]
NEGATIVE = [
    "Маки",
    "Раки",
    "Таки",
    "Баки",
    "Знаки",
    "Собаки",
    "Хаки",
    "Какие",
    "Подарки",
    "Активация",
    "Окей",
    "Может откроем окно",
    "Он тогда ушёл",
    "Открой Дискорд",
    "Зашёл в магазин",
    "Как интересно",
    "Не открывай дверь",
]


def synth(voice, rate, text):
    data = subprocess.check_output(
        ["espeak-ng", "-v", voice, "-s", str(rate), "--stdout", text]
    )
    with wave.open(io.BytesIO(data)) as source:
        x = np.frombuffer(source.readframes(source.getnframes()), "<i2") / 32768
        rate = source.getframerate()
    return np.interp(np.arange(0, len(x), rate / 16000), np.arange(len(x)), x).astype(
        "f"
    )


def detect(detector, x, offset=87):
    detector.reset()
    x = np.pad(x, (4096 + offset, 1024))
    highest = 0
    for i in range(0, len(x) - 511, 512):
        detector.feed(x[i : i + 512])
        highest = max(highest, detector.last_score)
    return highest


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--holdout", action="store_true")
    group.add_argument(
        "--extended",
        action="store_true",
        help="Four additional voices and four unseen rates",
    )
    args = parser.parse_args()
    if args.extended:
        voices, rates, seed = (
            ("ru+m1", "ru+f1", "ru+m4", "ru+f5"),
            (133, 157, 193, 211),
            48,
        )
    elif args.holdout:
        voices, rates, seed = ("ru+m2", "ru+f4"), (137, 183, 207), 24
    else:
        voices, rates, seed = ("ru+m3", "ru+f3"), (145, 175, 215), 23
    rng = np.random.default_rng(seed)
    for voice in voices:
        train = [synth(voice, rate, "Аки") for rate in range(130, 230, 10)]
        d = Detector({})
        d._configure({}, *_prepare(train))
        print(voice, "threshold", round(d.threshold, 3))
        for phrases in (POSITIVE, NEGATIVE):
            scores = []
            for text in phrases:
                row = []
                for rate in rates:
                    x = synth(voice, rate, text)
                    offset = (
                        int(rng.integers(256)) if args.extended or args.holdout else 87
                    )
                    row.append(detect(d, x, offset))
                    row.append(detect(d, x * 0.05, offset))
                    noise = rng.normal(size=x.size) * np.sqrt(np.mean(x * x)) / 10
                    row.append(detect(d, x + noise, offset))
                print(text, " ".join(f"{v:.2f}" for v in row))
                scores.append(row)
            hits = np.array(scores) >= d.threshold
            print(
                "hits (normal, quiet, white noise 20 dB)",
                hits.reshape(-1, 3).sum(axis=0),
                "of",
                len(hits) * len(rates),
            )
        for x in (np.zeros(16000 * 60), np.tile(train[0], 120)):
            start = time.process_time()
            detect(d, x)
            print(
                "CPU/audio", round((time.process_time() - start) / (len(x) / 16000), 5)
            )


if __name__ == "__main__":
    main()
