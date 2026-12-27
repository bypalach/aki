"""Compare two activity counts on the same local VAD intervals and profiles."""

import argparse
import hashlib
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aki.models import CAT
from aki.profile import (
    DEFAULT_THRESHOLD,
    Profile,
    VoiceError,
    references,
    sample_vectors,
)
from aki.russian import spoken
from aki.speech.recognition import voiced_frames
from aki.storage import Store
from aki.voice import Recognizer, resample, vad
from checks.voice_timing import segment
from checks.wake_pipeline import ENROLLMENT, VOICES

QUESTION = "Который час?"
CONTROL = (
    "Аки?",
    "Время.",
    "Стоп.",
    "Сейчас?",
    "Открой браузер.",
    "Скажи сколько сейчас времени?",
)


def clips(root):
    import torch

    torch.manual_seed(23)
    torch.set_num_threads(1)
    tts = CAT["Silero TTS"]
    with (root / tts.file).open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != tts.sha:
            raise ValueError("Проверьте Silero TTS.")
        source.seek(0)
        model = torch.package.PackageImporter(source).load_pickle("tts_models", "model")
    registration = vad(root)
    commands = vad(root, 330, minimum=160)
    for who in VOICES:
        for phrase in (*ENROLLMENT, QUESTION, *CONTROL):
            raw = model.apply_tts(text=spoken(phrase), speaker=who, sample_rate=24000)
            audio = np.pad(resample(raw.numpy(), 24000), (2400, 24000))
            detector = registration if phrase in ENROLLMENT else commands
            try:
                x, _ = segment(detector, audio)
            except ValueError:
                if phrase in ENROLLMENT or phrase == QUESTION:
                    raise
                print("VAD missed", who, phrase)
                continue
            yield who, phrase, x


def decision(profile, result):
    levels = []
    try:
        profile.verify_speaker(result, levels.append)
    except VoiceError as exc:
        return exc.code, levels[0] if levels else None
    return "VERIFIED", levels[0]


def degraded(x):
    # Replace the quiet end of the target with equally loud non-speech.
    windows = x[: (len(x) // 160) * 160].reshape(-1, 160)
    level = windows.std(axis=1)
    peak = level.max() * 0.035
    start = (
        np.flatnonzero(level > max(0.0015, peak, np.percentile(level, 10) * 1.5))[-1]
        + 1
    )
    rng = np.random.default_rng(932)
    burst = np.zeros((10, 160))
    t = np.arange(160) / 16000
    for kind in ("silence", "hum", "tone", "click", "white", "brown", "hiss"):
        for _ in range(32 if kind in ("white", "brown", "hiss") else 1):
            if kind in ("hum", "tone"):
                hz = 100 if kind == "hum" else 5000
                burst[:] = np.sin(2 * np.pi * hz * t)
            elif kind == "click":
                burst[:] = 0
                burst[:, 50] = 1
            elif kind != "silence":
                burst[:] = rng.normal(size=burst.shape)
                if kind == "brown":
                    burst[:] = np.cumsum(burst, axis=1)
                if kind == "hiss":
                    burst[:] = np.diff(burst, axis=1, prepend=0)
            sample = np.zeros_like(windows)
            sample[:start] = windows[:start]
            gain = peak * 0.9 / np.maximum(burst.std(axis=1, keepdims=True), 1e-6)
            gain[-4:] *= np.array([0.75, 0.5, 0.25, 0.1])[:, None]
            sample[start : start + len(burst)] = burst * gain
            yield kind, sample.ravel()


def check(root):
    rec = Recognizer(root)
    data = list(clips(root))
    profiles = {}
    assert DEFAULT_THRESHOLD == 68
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        for who in VOICES:
            vectors = []
            for speaker, text, x in data:
                if who == speaker and text in ENROLLMENT:
                    result = {}
                    rec.identify(x, result, enrollment=True, frames=voiced_frames(x))
                    vectors.append(sample_vectors(result))
            pair = references(vectors)
            profile = Profile(db)
            profile.load = lambda noisy=False, refs=pair: refs[int(noisy)]
            profiles[who] = profile

        totals = Counter()
        for speaker, text, x in data:
            if text in ENROLLMENT:
                continue
            old = voiced_frames(x)
            new = voiced_frames(x, speaker_segment=True)
            result = {}
            rec.identify(x, result, enrollment=False, frames=new)
            before = result if old == new else {}
            if old != new:
                rec.identify(x, before, enrollment=False, frames=old)
            for owner, profile in profiles.items():
                initial, _ = decision(profile, before)
                current, score = decision(profile, result)
                same = owner == speaker
                totals[("owner" if same else "other", initial, current)] += 1
                if same:
                    print(speaker, text, old, new, initial, current, score)
                else:
                    assert current != "VERIFIED", (speaker, owner, text, score)
                if same and speaker == "aidar" and text == QUESTION:
                    assert initial == "SHORT" and current == "VERIFIED"
                    for kind, sample in degraded(x):
                        count = voiced_frames(sample, speaker_segment=True)
                        assert count == voiced_frames(sample) < 65, (kind, count)
                        totals[("tail", kind, "SHORT")] += 1
                if initial == "VERIFIED":
                    assert initial == current
        for label, count in sorted(totals.items()):
            print(*label, count)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    check(parser.parse_args().models.resolve())
