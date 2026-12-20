"""Synthetic route coverage for every registered example, offline. No execution."""

import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from aki.assistant import create
from aki.core import activate
from aki.profile import Profile
from aki.storage import Store
from aki.voice import Voice, resample, vad


def pronounce(example):
    text = activate(example, True).lower()
    # Silero RU can omit Latin words completely, including the browser name.
    for written, sound in (
        ("в chrome ", "в хроме "),
        ("в spotify ", "в спотифай "),
        ("discord", "дискорд"),
        ("windows", "виндовс"),
        ("youtube", "ютуб"),
    ):
        text = text.replace(written, sound)
    return "Аки, " + text


def route(voice, detector, engine, skill):
    data = np.pad(
        resample(voice.render(pronounce(skill.example)), 24000), (3200, 24000)
    )
    detector.reset()
    for i in range(0, len(data) - 511, 512):
        detector.accept_waveform(data[i : i + 512])
    if detector.empty():
        return "vad"
    x = np.array(detector.front.samples, dtype="f")
    detector.pop()
    if not detector.empty():
        return "vad"
    result = voice.recognize(x, "continuous")
    command = activate(result.get("text", ""))
    if not command:
        return "name"
    if not Profile.confident(result):
        return "unclear"
    parts = engine.split_sequence(result.get("discord_command") or command, "voice")
    skills = [engine.match(p)[0] for p in parts]
    if skills == [skill]:
        return "matched"
    return "unknown" if skills == [None] else "different"


def check(root, speaker):
    def offline(*args, **kwargs):
        raise AssertionError("Network access during speech benchmark")

    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        patch("socket.socket.connect", offline),
        patch("socket.getaddrinfo", offline),
    ):
        db.set("speaker", speaker)
        db.set("verify", False)
        engine = create(db)
        engine.ai = None
        voice = Voice(db, None, None, None)
        voice.root = voice.rec.root = root
        voice.builtin = root / "v4_ru.pt"
        detector = vad(root)
        counts = Counter()
        for key, skill in engine.skills.items():
            outcome = route(voice, detector, engine, skill)
            counts[outcome] += 1
            print(key, outcome, flush=True)
        print("Synthetic routing only", dict(counts), "total", counts.total())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--speaker", default="baya")
    opts = parser.parse_args()
    check(opts.root, opts.speaker)
