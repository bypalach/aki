"""Offline sustained Silero + acoustic wake checks. Never dispatch or save speech."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path
from threading import Event
from time import perf_counter, perf_counter_ns, process_time
from types import SimpleNamespace

import numpy as np
import psutil

from aki.speech.capture import FRAME, RATE, Capture, Stats
from aki.speech.endpoint import Endpoint
from aki.speech.wake import _prepare
from aki.voice import vad
from checks.wake020 import NEGATIVE, POSITIVE, synth

VOICES = ("ru+m3", "ru+f3")
RATES = (145, 175, 215)
CALIBRATION = range(130, 230, 10)
SECONDS = 4
SIZE = RATE * SECONDS
HOUR = 3600 // SECONDS
KINDS = ("silence", "noise", "impulses", "speech", "speech_noise", "speech_impulses")


def fixtures(cache=None):
    """Use the existing wake020 fixtures, with no access to microphone or profile."""
    keys = [(v, n, "Аки") for v in VOICES for n in CALIBRATION]
    keys.extend((v, n, t) for v in VOICES for n in RATES for t in NEGATIVE + POSITIVE)
    if cache:
        with np.load(cache, allow_pickle=False) as archive:
            data = {k: archive[str(k)] for k in keys}
    else:
        data = {k: synth(*k) for k in keys}
    if any(
        x.ndim != 1 or not 0 < x.size <= SIZE - 24000 or not np.isfinite(x).all()
        for x in data.values()
    ):
        raise ValueError("Expected finite, short, 16 kHz mono wake020 fixtures")
    return data


def scenario(data, n, rng, *, speech_only=False):
    """Every slot is exactly 125 blocks. None contains the intended wake phrase."""
    kind = KINDS[3] if speech_only else KINDS[n % len(KINDS)]
    x = np.zeros(SIZE, dtype="f")
    phrase = None
    if kind.startswith("speech"):
        index = n if speech_only else (n // 6 * 3 + n % 6 - 3)
        phrase = NEGATIVE[index % len(NEGATIVE)]
        variant = index // len(NEGATIVE)
        voice = VOICES[variant % len(VOICES)]
        rate = RATES[(variant // len(VOICES)) % len(RATES)]
        sample = data[voice, rate, phrase]
        left = int(rng.integers(4096, 8001))
        x[left : left + len(sample)] = sample * rng.uniform(0.12, 0.90)
    if "noise" in kind:
        x += rng.normal(0, 0.003, SIZE).astype("f")
    if "impulses" in kind:
        # Synthetic short broadband disturbances, not real keyboard recordings.
        for pos in rng.integers(0, SIZE - 256, size=15):
            x[pos : pos + 256] += rng.normal(0, 0.04, 256).astype("f")
    return kind, phrase, np.clip(x, -1, 1)


def percentiles(hist):
    """Nearest-rank microsecond percentiles, without retaining a per-block log."""
    counts = hist.cumsum()
    if not counts[-1]:
        return {}
    return {
        f"p{p}": int(np.searchsorted(counts, math.ceil(p * counts[-1] / 100)))
        for p in (50, 95, 99)
    }


class Runner:
    def __init__(self, root, data, voice):
        self.candidates = 0
        self.data = data
        self.voice = voice
        self.endpoint = Endpoint(
            vad(root, 330, minimum=160), {}, Stats(), self.notify, "continuous"
        )
        calibration = [data[voice, rate, "Аки"] for rate in CALIBRATION]
        lengths, vectors, threshold = _prepare(calibration)
        # Same quantization as the DPAPI profile, but no user data or file writes.
        self.endpoint.wake._configure({}, lengths, vectors, round(threshold, 2))

    def notify(self, key, value):
        if (key, value) == ("voice_step", "WAKE_CANDIDATE"):
            self.candidates += 1

    def slot(self, x, hist=None):
        """Measure a four-second labelled window within the continuous stream."""
        e = self.endpoint
        start = self.candidates
        row = Counter()
        for block in x.reshape(-1, FRAME):
            before = perf_counter_ns()
            e.accept_waveform(block)
            if not e.empty():
                s = e.front
                row["segments"] += 1
                row["tagged"] += int(s.hit)
                row["isolated"] += int(s.only_wake)
                e.pop()
            if hist is not None:
                elapsed_us = (perf_counter_ns() - before + 500) // 1000
                hist[min(elapsed_us, len(hist) - 1)] += 1
                row["over_32ms"] += int(elapsed_us > 32000)
        row["candidates"] = self.candidates - start
        row["candidate_slots"] = int(self.candidates > start)
        row["tagged_slots"] = int(row["tagged"] > 0)
        row["slots"] = 1
        return row

    def probes(self):
        """Repeat identical positives before and after a background run."""
        rows = Counter()
        for rate in RATES:
            for phrase in POSITIVE:
                clip = self.data[self.voice, rate, phrase]
                rows.update(self.slot(np.pad(clip, (8000, SIZE - len(clip) - 8000))))
        return dict(rows)

    def burst(self):
        """52 negatives test state retention, not a reconstruction of the owner's log."""
        pre = self.probes()
        rows = Counter()
        rng = np.random.default_rng(52)
        for n in range(52):
            _, _, x = scenario(self.data, n, rng, speech_only=True)
            rows.update(self.slot(x))
        post = self.probes()
        dropped = overflow(self.endpoint)
        return {
            "before": pre,
            "negative": dict(rows),
            "after": post,
            "gap_blocks": dropped,
            "after_gap": self.probes(),
            "negative_to_52_segments": self.until_segments(52),
            "after_52_segments": self.probes(),
        }

    def until_segments(self, target):
        """52 released segments may take more than 52 speech windows."""
        rows = Counter()
        rng = np.random.default_rng(52)
        for n in range(4 * target):
            _, _, x = scenario(self.data, n, rng, speech_only=True)
            rows.update(self.slot(x))
            if rows["segments"] >= target:
                return dict(rows)
        raise RuntimeError(f"Insufficient segments for the {target}-segment control")


def overflow(endpoint):
    """Exercise the actual bounded queue; reset on loss as in Voice.listen."""
    stats = Stats()
    capture = Capture(RATE, lambda: 0, Event(), stats, capacity=2)
    status = SimpleNamespace(input_overflow=False)
    for _ in range(5):
        capture.callback(np.ones((FRAME, 1), dtype="f"), FRAME, None, status)
    _, gap = capture.read(FRAME)
    if not gap:
        raise RuntimeError("Missing capture overflow notification")
    endpoint.reset()
    if endpoint.ring.offset or not endpoint.empty() or endpoint.hit is not None:
        raise RuntimeError("State leaked across an input gap")
    return stats.lost


def background(runner, slots, seed=20261222, progress=None):
    """Bounded stats per scene class; no reset, no repeated silence fast path."""
    if type(slots) is not int or slots < 1:
        raise ValueError("Expected a positive number of four-second slots")
    process = psutil.Process()
    hist = np.zeros(100001, dtype=np.int64)
    rng = np.random.default_rng(seed)
    rows = {k: Counter() for k in KINDS}
    false_phrases = Counter()
    rss = start_rss = peak = process.memory_info().rss
    start = perf_counter()
    cpu = 0.0
    initial_offset = runner.endpoint.ring.offset
    for n in range(slots):
        kind, phrase, x = scenario(runner.data, n, rng)
        mark = process_time()
        row = runner.slot(x, hist)
        cpu += process_time() - mark
        rows[kind].update(row)
        if phrase and row["candidates"]:
            false_phrases[phrase] += row["candidates"]
        if (n + 1) % 15 == 0 or n + 1 == slots:
            rss = process.memory_info().rss
            peak = max(peak, rss)
        if progress and (n + 1) % HOUR == 0:
            progress(
                {
                    "hours": (n + 1) // HOUR,
                    "rss": rss,
                    "candidates": sum(r["candidates"] for r in rows.values()),
                    "cpu_seconds": round(cpu, 3),
                }
            )
    total = Counter()
    for row in rows.values():
        total.update(row)
    if runner.endpoint.ring.offset - initial_offset != slots * SIZE:
        raise RuntimeError("Unexpected reset during continuous background")
    seconds = slots * SECONDS
    return {
        "slots": slots,
        "blocks": int(hist.sum()),
        "audio_seconds": seconds,
        "tagged_slot_fraction": total["tagged_slots"] / slots,
        "candidate_slot_fraction": total["candidate_slots"] / slots,
        "seed": seed,
        "total": dict(total),
        "classes": rows,
        "negative_candidates": dict(false_phrases),
        "candidates_per_hour": total["candidates"] * 3600 / seconds,
        "block_us": percentiles(hist),
        "cpu_seconds": round(cpu, 3),
        "cpu_per_audio_pct": round(100 * cpu / seconds, 4),
        "wall_seconds": round(perf_counter() - start, 3),
        "start_rss": start_rss,
        "sampled_peak_rss": peak,
        "end_rss": rss,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument(
        "--cache", type=Path, help="Optional pre-generated synthetic wake020 NPZ"
    )
    parser.add_argument("--voice", choices=VOICES, default=VOICES[0])
    parser.add_argument("--hours", type=int, choices=range(1, 13), default=8)
    parser.add_argument("--burst-only", action="store_true")
    args = parser.parse_args()
    data = fixtures(args.cache)
    for voice in VOICES:
        runner = Runner(args.models, data, voice)
        print(json.dumps({"voice": voice, "burst": runner.burst()}), flush=True)
    if not args.burst_only:
        runner = Runner(args.models, data, args.voice)
        before = runner.probes()
        report = background(
            runner,
            args.hours * HOUR,
            progress=lambda p: print(json.dumps(p), flush=True),
        )
        print(
            json.dumps(
                {
                    "voice": args.voice,
                    "before": before,
                    "background": report,
                    "after": runner.probes(),
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
