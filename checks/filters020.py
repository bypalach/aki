"""A/B measurement on identical synthetic inputs. No microphone, files or actions."""

import argparse
import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

import numpy as np
import soxr

from aki.core import clean as clean_text
from aki.speech.backends import Pool
from aki.speech.capture import FRAME, RATE
from aki.speech.filters import FilterChain, PlaybackReference
from aki.speech.lab import dbfs, metrics
from aki.storage import Store
from aki.voice import Recognizer, Voice
from checks.bench_stt020 import synthesize

# A known quiet interval to let the expander see the stationary floor.
LEAD = 40 * FRAME


def blocks(mic, settings, timing, playback=None, rate=48000):
    """Write 768 DAC samples at a time, 50 ms ahead of the capture clock."""
    reference = PlaybackReference()
    chain = FilterChain(settings, reference)
    far = soxr.resample(playback, RATE, rate) if playback is not None else None
    cursor = 0
    result = []
    for i in range(0, len(mic), FRAME):
        if far is not None:
            while cursor < len(far) and cursor / rate < (i + FRAME) / RATE + 0.05:
                block = far[cursor : cursor + 768]
                reference.write(
                    block, rate, cursor / rate, last=cursor + len(block) == len(far)
                )
                cursor += len(block)
        frame = mic[i : i + FRAME]
        started = perf_counter()
        result.append(chain.process(frame, i / RATE, far is not None))
        timing.append(1000 * (perf_counter() - started))
    return np.concatenate(result)


def shifted(x, ms):
    return np.pad(x, (round(ms * RATE / 1000), 0))[: len(x)]


def pair_clips(clips, rate=48000):
    rng = np.random.default_rng(2048)
    samples = []
    times = {"highpass_gate": [], "echo": []}
    steady = []
    echo_only = []
    double = []
    started = process_time()
    for i, (_, phrase, clean) in enumerate(clips):
        # Keep both talkers below full-scale without non-linear limiting.
        clean = clean * np.float32(0.75)
        x = np.pad(clean, (LEAD, 0))
        hiss = rng.normal(0, 0.007, len(x))
        rumble = 0.034 * np.sin(2 * np.pi * 30 * np.arange(len(x)) / RATE)
        room = (x + hiss + rumble).astype("f")
        filtered = blocks(
            room, {"highpass": True, "noise_gate": True}, times["highpass_gate"]
        )
        steady.append((room[LEAD // 2 : LEAD], filtered[LEAD // 2 : LEAD]))
        # Another voice, with a different utterance. Include a second acoustic
        # path deliberately absent from the single-path subtraction model.
        start = 0 if i >= len(clips) // 2 else len(clips) // 2
        partner = clips[start + (i + 1) % (len(clips) // 2)][2]
        far = np.zeros_like(clean)
        far[: min(len(far), len(partner))] = partner[: len(far)]
        room_echo = 0.31 * shifted(far, 41) + 0.06 * shifted(far, 52)
        room_echo += rng.normal(0, 0.0006, len(far)).astype("f")
        echo_settings = {"echo_filter": True}
        echo_out = blocks(room_echo, echo_settings, times["echo"], far, rate)
        echo_only.append((room_echo, echo_out))
        mixed = clean + room_echo
        cleaned = blocks(mixed, echo_settings, times["echo"], far, rate)
        double.append((mixed - clean, cleaned - clean))
        samples.append(
            (
                phrase,
                {
                    "quiet": clean,
                    "room": room[LEAD:],
                    "room_filtered": filtered[LEAD:],
                    "double": mixed,
                    "double_filtered": cleaned,
                },
            )
        )
    duration = process_time() - started

    def levels(pairs):
        return [round(dbfs(np.concatenate(axis)), 3) for axis in zip(*pairs)]

    measurements = {
        "floor_dbfs": levels(steady),
        "echo_dbfs": levels(echo_only),
        "double_error_dbfs": levels(double),
        "synthesis_excluded_cpu_seconds": round(duration, 4),
        "process_ms_p50_p95_p99": {
            k: np.round(np.percentile(t, [50, 95, 99]), 4).tolist()
            for k, t in times.items()
        },
    }
    return samples, measurements


def interrupt_clips(models, rate):
    """Different voices and an overlapping, unrelated Silero reply."""
    import torch

    torch.manual_seed(210)
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        voice = Voice(db, lambda *_: None, None, None)
        voice.builtin = models / "v4_ru.pt"

        def say(phrase):
            return soxr.resample(voice.render(phrase), 24000, RATE)

        answer = say("Сегодня на улице хорошая погода, а завтра будет холодно.")
        samples = []
        for speaker in ("kseniya", "eugene"):
            db.set("speaker", speaker)
            for phrase in (
                "Аки, стоп.",
                "Аки, замолчи.",
                "Аки, подожди.",
                "Нет, я имел в виду другое.",
            ):
                near = np.pad(say(phrase) * 0.75, (6400, 4800))
                far = answer[: len(near)]
                mixed = near + 0.31 * shifted(far, 41) + 0.06 * shifted(far, 52)
                filtered = blocks(mixed, {"echo_filter": True}, [], far, rate)
                samples.append(
                    (
                        phrase,
                        {"quiet": near, "double": mixed, "double_filtered": filtered},
                    )
                )
        return samples


def tokens(text):
    return clean_text(text).replace(",", " ").split()


def score(items):
    report = {k: round(v, 4) for k, v in metrics(items).items() if k in ("wer", "cer")}
    report["exact"] = sum(tokens(a) == tokens(b) for a, b, _ in items)
    negations = [tokens(b) for a, b, _ in items if tokens(a)[0] == "не"]
    if negations:
        report["preserved_ne"] = sum(b[:1] == ["не"] for b in negations)
    return report


def evaluate(pool, key, samples, verbose=False):
    rows = {}
    try:
        pool.warmup(key)
        for phrase, group in samples:
            for name, x in group.items():
                start = perf_counter()
                text = pool.transcribe(key, x)
                if verbose:
                    print(key, name, phrase, "→", text, flush=True)
                rows.setdefault(name, []).append(
                    (phrase, text, 1000 * (perf_counter() - start))
                )
        return {name: score(items) for name, items in rows.items()}
    finally:
        pool.unload()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument(
        "--rate", type=int, choices=(16000, 44100, 48000), default=48000
    )
    parser.add_argument("--only", nargs="*", default=["vosk", "giga"])
    parser.add_argument("--interrupt", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if args.interrupt:
        data = interrupt_clips(args.models, args.rate)
    else:
        clips = synthesize(args.models)
        data, measured = pair_clips(clips, args.rate)
        print(json.dumps(measured), flush=True)
    pool = Pool(args.models, Recognizer(args.models), {"stt_threads": 1})
    for key in args.only:
        print(key, json.dumps(evaluate(pool, key, data, args.verbose)), flush=True)


if __name__ == "__main__":
    main()
