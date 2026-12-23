"""Offline STT comparison using identical Silero utterances, without a dispatcher."""

import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import soxr

from aki.models import CAT, valid
from aki.speech.backends import Pool
from aki.speech.lab import metrics
from aki.voice import Recognizer

PHRASES = ("Аки, который час?", "Открой Дискорд.", "Не открывай Дискорд.")


def synthesize(root):
    import torch

    if not valid(root, "Silero TTS", full=True):
        raise ValueError("Проверьте Silero TTS.")
    torch.manual_seed(23)
    torch.set_num_threads(1)
    with (root / CAT["Silero TTS"].file).open("rb") as source:
        model = torch.package.PackageImporter(source).load_pickle("tts_models", "model")
    clips = []
    for voice in ("aidar", "baya"):
        for phrase in PHRASES:
            x = model.apply_tts(text=phrase, speaker=voice, sample_rate=24000).numpy()
            audio = np.pad(soxr.resample(x, 24000, 16000), (3200, 4800))
            clips.append((voice, phrase, audio))
    return clips


def measure(pool, key, clips):
    warm = pool.warmup(key)
    results = []
    duration = 0
    for voice, reference, audio in clips:
        start = perf_counter()
        text = pool.transcribe(key, audio)
        ms = (perf_counter() - start) * 1000
        results.append((reference, text, ms))
        duration += len(audio) / 16000
        print(key, voice, reference, repr(text), round(ms, 1), flush=True)
    summary = metrics(results)
    summary.update(
        load_warmup_ms=warm, rtf=sum(r[2] for r in results) / (1000 * duration)
    )
    print(key, json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("--threads", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--beam", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args()
    pool = Pool(
        args.models,
        Recognizer(args.models),
        {"stt_threads": args.threads, "stt_beam": args.beam},
    )
    keys = args.only or pool.available()
    if not keys:
        parser.error("No STT models found")
    clips = synthesize(args.models)
    for key in keys:
        try:
            measure(pool, key, clips)
        finally:
            pool.unload()


if __name__ == "__main__":
    main()
