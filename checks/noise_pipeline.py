"""Repeatable synthetic voice comparison from AKI sources. Never executes actions."""

from contextlib import closing
from tempfile import TemporaryDirectory
from pathlib import Path
from collections import Counter
from argparse import ArgumentParser
from unittest.mock import Mock
import numpy as np
from aki.assistant import create
from aki.storage import Store
from aki.voice import Voice, resample, vad
from aki.core import activate
from aki.profile import Profile, references, sample_vectors, DEFAULT_THRESHOLD
from checks.wake_pipeline import ENROLLMENT, VOICES

PHRASES = [
    ("Аки, открой ютуб", "youtube"),
    ("Аки, скажи сколько сейчас времени", "time"),
    ("Аки, отключи микрофон", "mute_mic"),
    ("Аки, поставь таймер на пять минут", "timer"),
    ("Эй, Аки, который час", "time"),
    ("Слушай, Аки, открой ютуб", "youtube"),
    ("Окей, открой ютуб", ""),
    ("Привет, как дела", ""),
    ("Он сказал, открой браузер", ""),
]


def check(models):
    rng = np.random.default_rng(1946)
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        v = Voice(db, None, None, None)
        v.root = v.rec.root = models
        engine = create(db, desktop=Mock())
        profile = Profile(db)
        refs = {}
        samples = {}

        def synth(phrase):
            audio = resample(v.render(phrase), 24000)
            return np.pad(audio, (2400, 12800))

        def analyze(audio, *, enrollment=False):
            detector = vad(models)
            for i in range(0, len(audio), 512):
                detector.accept_waveform(audio[i : i + 512])
            detector.flush()
            if detector.empty():
                return {}
            return v.rec.decode(
                np.asarray(detector.front.samples, dtype="f").copy(),
                enrollment=enrollment,
            )

        for voice in VOICES:
            db.set("speaker", voice)
            refs[voice] = references(
                [
                    sample_vectors(analyze(synth(text), enrollment=True))
                    for text in ENROLLMENT
                ]
            )
            samples[voice] = [synth(text) for text, _ in PHRASES]
        print(
            f"Five synthetic speakers. Threshold {DEFAULT_THRESHOLD}. Six wake phrases and three controls per voice.",
            flush=True,
        )
        for snr in (None, 20, 10, 5):
            counts = Counter()
            for speaker in VOICES:
                for audio, (_, intent) in zip(samples[speaker], PHRASES):
                    if snr is not None:
                        signal = np.sqrt(np.mean(audio[2400:-12800] ** 2))
                        noise = rng.normal(
                            0, signal / (10 ** (snr / 20)), len(audio)
                        ).astype("f")
                        audio = np.clip(audio + noise, -1, 1)
                    data = analyze(audio)
                    if intent and activate(data.get("text", "")):
                        counts["name"] += 1
                    for owner, vec in refs.items():
                        profile.load = lambda noisy=False: vec[int(noisy)]
                        if owner != speaker:
                            try:
                                profile.verify_speaker(data, lambda _: None)
                                counts["speaker_only"] += 1
                            except ValueError:
                                pass
                            try:
                                if profile.authorize(data, manual=True):
                                    counts["manual"] += 1
                            except ValueError:
                                pass
                        try:
                            cmd = profile.authorize(data)
                        except ValueError:
                            cmd = ""
                        if not cmd:
                            continue
                        if not intent:
                            counts["control"] += 1
                        elif owner != speaker:
                            counts["different"] += 1
                        else:
                            counts["same"] += 1
                            match = engine.match(cmd)[0]
                            if match and match.name == intent:
                                counts["intent"] += 1
            print(
                "SNR",
                snr,
                "name",
                counts["name"],
                "same",
                counts["same"],
                "intent",
                counts["intent"],
                "of 30; other voice",
                counts["different"],
                "of 120; control",
                counts["control"],
                "of 75; other speaker alone",
                counts["speaker_only"],
                "of 180; manual other voice",
                counts["manual"],
                "of 180",
                flush=True,
            )
        assert not db.rows("event") and not engine.desktop.mock_calls
        print("No actions, microphone recordings, or saved profiles.")


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("models", type=Path)
    check(p.parse_args().models)
