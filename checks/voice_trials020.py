"""Compare first-segment name verdicts on the synthetic AKI acceptance sheet.

No real profiles, devices, dispatch, or saved speech. Provide a directory with
one recognizer, v4_ru.pt and vad.onnx. Additional counters for the detector
and the tagged segment overlap the verdicts and are never added to them.
"""

import argparse
import csv
import json
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from aki.speech.capture import FRAME, RATE, Stats
from aki.speech.endpoint import Endpoint
from aki.speech.wake import _prepare
from aki.storage import Store
from aki.voice import Voice, resample, vad
from checks.wake_pipeline import VOICES

SHEET = Path(__file__).resolve().parents[1] / "docs" / "VOICE-CHECK-020.tsv"
SPEED = {"быстро": 1.10, "медленно": 0.90, "обычно": 1, "тихо": 1}


def example(raw, style, rng):
    """Time and pitch change together. Scale quiet clips before measuring SNR."""
    rate = round(RATE / SPEED[style])
    x = resample(raw, 24000, rate)
    if style == "тихо":
        x *= 0.10
    clean = np.pad(x, (int(rng.integers(4096, 4608)), 2 * RATE))
    noise = rng.normal(0, np.sqrt(np.mean(x**2)) / 10, len(clean)).astype("f")
    return clean, np.clip(clean + noise, -1, 1)


def evaluate(voice, detector, pcm):
    """Keep the first segment for the app verdict. Also observe the entire clip."""
    detector.reset()
    first = None
    candidate = False
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        detector.accept_waveform(pcm[i : i + FRAME])
        if detector.wake.last_score >= detector.wake.threshold:
            candidate = True
        if not detector.empty():
            if first is None:
                first = detector.front
            detector.pop()
    if first is None:
        return candidate, False, "NO_SEGMENT"
    audio = first.samples.copy()
    result = voice.recognize(audio, "wake_test", speaker_audio=first.speaker_samples())
    if first.hit:
        result.update(acoustic_wake=True, wake_score=first.score)
    codes, _ = voice.profile.test_name(audio, result)
    return candidate, first.hit, codes[-1]


def run(models, key, speakers):
    import torch

    torch.manual_seed(49)
    torch.set_num_threads(1)
    with SHEET.open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.reader(f, delimiter="\t"))[1:]
    assert [row[2] for row in records] == ["1"] * 20 + ["0"] * 34
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        db.set("stt_primary", key)
        db.set("okay", False)
        db.set("stt_threads", 1)
        db.set("stt_device", "cpu")
        with patch("aki.voice.model_root", return_value=models):
            voice = Voice(db, None, None, None)
        voice.builtin = models / "v4_ru.pt"
        if voice.pool.available() != [key]:
            raise ValueError("Use a separate directory with exactly the chosen STT.")
        detector = Endpoint(
            vad(models, 330, minimum=160), db, Stats(), lambda *_: None, "wake_test"
        )
        totals = Counter()
        try:
            for speaker in speakers:
                db.set("speaker", speaker)
                rng = np.random.default_rng(4900 + VOICES.index(speaker))
                prompts = ["Аки", "Аки?", "Аки.", "Аки!"]
                # Use ten different rates, disjoint from the four trial styles.
                rates = (
                    14500,
                    14900,
                    15200,
                    15500,
                    15800,
                    16200,
                    16500,
                    16800,
                    17100,
                    17500,
                )
                clips = [
                    resample(voice.render(prompts[i % 4]), 24000, rate)
                    for i, rate in enumerate(rates)
                ]
                lengths, vectors, threshold = _prepare(clips)
                detector.wake._configure(db, lengths, vectors, round(threshold, 2))
                report = Counter()
                for row in records:
                    raw = voice.render(row[1])
                    group = "positive" if row[2] == "1" else "negative"
                    for condition, pcm in zip(
                        ("clean", "snr20"), example(raw, row[3], rng)
                    ):
                        candidate, tagged, verdict = evaluate(voice, detector, pcm)
                        k = f"{condition}.{group}."
                        report[k + "clips"] += 1
                        report[k + "candidate_anywhere"] += int(candidate)
                        report[k + "tagged_first"] += int(tagged)
                        report[k + "verdict." + verdict] += 1
                        if group == "negative" and (
                            candidate or verdict in ("WAKE_FOUND", "WAKE_CANDIDATE")
                        ):
                            print(
                                "control",
                                speaker,
                                row[0],
                                condition,
                                candidate,
                                tagged,
                                verdict,
                                flush=True,
                            )
                totals.update(report)
                print(
                    speaker,
                    round(threshold, 2),
                    json.dumps(report, sort_keys=True),
                    flush=True,
                )
            print("total", json.dumps(totals, sort_keys=True), flush=True)
        finally:
            voice.pool.unload()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("key", choices=["vosk", "giga"])
    parser.add_argument("--voices", choices=VOICES, nargs="+", default=VOICES)
    args = parser.parse_args()
    run(args.models, args.key, args.voices)
