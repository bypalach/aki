"""Synthetic route coverage for every registered example, offline. No execution."""

import argparse
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from aki.assistant import create
from aki.command_speech import review
from aki.core import activate
from aki.dictation import Dictation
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


def segment(voice, detector, skill):
    data = np.pad(
        resample(voice.render(pronounce(skill.example)), 24000), (3200, 24000)
    )
    detector.reset()
    for i in range(0, len(data) - 511, 512):
        detector.accept_waveform(data[i : i + 512])
    if detector.empty():
        return None
    x = np.array(detector.front.samples, dtype="f")
    detector.pop()
    if not detector.empty():
        return None
    return x


def classify(engine, skill, command, confident=True):
    if not command:
        return "name"
    if not confident:
        return "unclear"
    parts = engine.split_sequence(command, "voice")
    skills = [engine.match(p)[0] for p in parts]
    if skills == [skill]:
        return "matched"
    return "unknown" if skills == [None] else "different"


def check(root, speaker, compare=False):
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
        second = Dictation(root) if compare else None
        counts, raw, proposals = Counter(), Counter(), Counter()
        for key, skill in engine.skills.items():
            x = segment(voice, detector, skill)
            if x is None:
                print(key, "vad", flush=True)
                counts["vad"] += 1
                continue
            result = voice.recognize(x, "continuous")
            command = activate(result.get("text", ""))
            confident = Profile.confident(result)
            if command and confident:
                command = result.get("discord_command") or command
            outcome = classify(engine, skill, command, confident)
            counts[outcome] += 1
            row = [key, outcome]
            if second:
                # The comparison deliberately decodes every sample, even when
                # the desktop would neither activate nor consult a second ASR.
                text = second.text(x)
                other = classify(engine, skill, activate(text))
                raw[other] += 1
                row.append(other)
                offer = (
                    review(
                        engine,
                        command,
                        uncertain=not confident,
                        named=True,
                        read=lambda: text,
                        step=lambda _: None,
                    )
                    if command
                    else None
                )
                if offer:
                    label = "already_matched" if outcome == "matched" else "miss"
                    if offer.skill != key:
                        label = "different"
                    proposals[label] += 1
                    row.append("proposed:" + label)
            print(*row, flush=True)
        print("Synthetic routing only", dict(counts), "total", counts.total())
        if second:
            print("GigaAM raw (no confidence filter)", dict(raw), "total", raw.total())
            print("Requires explicit review (excluded from matches)", dict(proposals))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--speaker", default="baya")
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Also compare GigaAM v4 on identical PCM without acting",
    )
    opts = parser.parse_args()
    check(opts.root, opts.speaker, opts.compare)
