"""Measure wake, verification and intent separately. No user audio, networking or actions."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import numpy as np

from aki.assistant import create
from aki.core import activate
from aki.profile import Profile, VoiceError, references, sample_vectors
from aki.storage import Store
from aki.voice import Voice, resample, vad

ENROLLMENT = [
    "Подскажи пожалуйста, сколько сейчас времени и какая сегодня погода.",
    "Сегодня я настраиваю персональный голосовой помощник на своём компьютере.",
    "Расскажи мне пожалуйста, какие задачи мне нужно выполнить сегодня утром.",
]
BASIC = [
    ("который час", "time"),
    ("открой ютуб", "youtube"),
    ("открой браузер", "app"),
    ("сделай потише", "sound"),
    ("усни", "sleep"),
    ("проснись", "wake"),
    ("замолчи", "silence"),
    ("отключи микрофон", "mute_mic"),
    ("поставь таймер на пять минут", "timer"),
    ("открой пожалуйста браузер и покажи погоду", None),
]
EXTRA = [
    ("какая сегодня дата", "date"),
    ("состояние компьютера", "status"),
    ("открой блокнот", "app"),
    ("сколько сейчас времени", "time"),
]
OTHER = [
    "А как открыть ютуб",
    "Он сказал, открой браузер",
    "Выключи звук",
    "Привет, как дела",
    "А когда мы идём",
    "Пожалуйста, закрой окно",
]
VOICES = ["aidar", "baya", "kseniya", "xenia", "eugene"]


def samples():
    for yes, prefix in [(True, "Аки"), (False, "Окей")]:
        for text, expected in BASIC:
            yield "main", yes, f"{prefix}, {text}", expected
        yield "main", yes, f"Эй, {prefix}, который час", "time"
        yield "main", yes, f"Слушай, {prefix}, открой ютуб", "youtube"
    for text in OTHER:
        yield "main", False, text, None
    for yes, prefix in [(True, "Аки"), (False, "Окей")]:
        for text, expected in EXTRA:
            yield "extra", yes, f"{prefix}, {text}", expected


def evaluate(models, voices, *, controls=False):
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        engine = create(db, desktop=Mock())
        voice = Voice(db, None, None, None)
        voice.root = voice.rec.root = models

        def say(text, *, enrollment=False):
            audio = resample(voice.render(text), 24000)
            detector = vad(models)
            for i in range(0, len(audio), 512):
                detector.accept_waveform(audio[i : i + 512])
            detector.flush()
            if detector.empty():
                return {}
            return voice.rec.decode(
                np.asarray(detector.front.samples, dtype="f").copy(),
                enrollment=enrollment,
            )

        results = []
        rejected = Counter()
        # Use exactly the original sequence before adding more controls.
        profiles, trials = {}, []
        for speaker in voices:
            db.set("speaker", speaker)
            refs = [sample_vectors(say(text, enrollment=True)) for text in ENROLLMENT]
            # In-memory reference to make the measurement portable. The separate
            # voice_pipeline integration test exercises the complete Windows enrollment.
            profile = Profile(db)
            pair = references(refs)
            profile.load = lambda noisy=False, ref=pair: ref[int(noisy)]
            if controls:
                profiles[speaker] = profile
            for group, positive, phrase, expected in samples():
                result = say(phrase)
                wake = bool(activate(result.get("text", "")))
                if controls and positive and wake:
                    trials.append((speaker, result))
                try:
                    authorized = profile.authorize(result)
                except VoiceError as exc:
                    rejected[exc.code] += 1
                    authorized = ""
                skill = engine.match(authorized)[0] if authorized else None
                match = bool(skill and skill.name == expected)
                results.append(
                    (
                        group,
                        positive,
                        wake,
                        bool(authorized),
                        expected is not None,
                        match,
                    )
                )
                print(
                    speaker,
                    phrase,
                    "→",
                    result.get("text", ""),
                    wake,
                    bool(authorized),
                    match,
                    flush=True,
                )
        if controls:
            different = Counter()
            for speaker, result in trials:
                for owner, profile in profiles.items():
                    if owner == speaker:
                        continue
                    try:
                        accepted = profile.authorize(result)
                    except VoiceError as exc:
                        different[exc.code] += 1
                    else:
                        different["accepted" if accepted else "ignored"] += 1
            print("Other synthetic profiles", dict(different), flush=True)
            for speaker in voices:
                db.set("speaker", speaker)
                for prefix in ("Таки", "Паки", "Маки", "Пока", "Окей", "А как"):
                    result = say(f"{prefix}, открой блокнот")
                    wake = bool(activate(result.get("text", "")))
                    print(speaker, prefix, "control wake", wake, flush=True)
                    assert not wake, f"Near-name control activated: {speaker} {prefix}"
        assert not engine.desktop.mock_calls
        for subset in ["main", "extra"]:
            for yes in [True, False]:
                rows = [r for r in results if r[:2] == (subset, yes)]
                print(
                    subset,
                    "positive" if yes else "negative",
                    len(rows),
                    "wake",
                    sum(r[2] for r in rows),
                    "authorized",
                    sum(r[3] for r in rows),
                    "intent",
                    sum(r[5] for r in rows),
                    "of",
                    sum(r[4] for r in rows),
                )
        print("Authorization rejections", dict(rejected))
        assert not any(not r[1] and r[3] for r in results), (
            "A control reached authorization"
        )
        print(
            "PASS: no control authorized. This is not an estimate of real-world accuracy."
        )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("--voices", choices=VOICES, nargs="+", default=VOICES)
    parser.add_argument("--controls", action="store_true")
    args = parser.parse_args()
    evaluate(args.models, args.voices, controls=args.controls)
