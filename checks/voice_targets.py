"""Measure both handler and target on synthetic Windows requests. Never call a skill."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from aki.assistant import create
from aki.catalog import names_for
from aki.command_speech import review
from aki.core import activate
from aki.dictation import Dictation
from aki.profile import Profile, VoiceError, references, sample_vectors
from aki.storage import Store
from aki.voice import Voice, resample, vad
from checks.wake_pipeline import ENROLLMENT, VOICES

# Expected app identity is distinct from the generic 'app' or 'desk_switch' handler.
CASES = (
    ("open", "Аки, открой дискорд", "app", "discord"),
    ("switch", "Аки, переключись на дискорд", "desk_switch", "discord"),
    ("steam", "Аки, открой стим", "app", "steam"),
    ("taskmgr", "Аки, открой диспетчер задач", "place_Taskmgr.exe", ""),
    ("sleep", "Аки, усни", "sleep", ""),
    ("time", "Аки, который час", "time", ""),
    ("negative", "Аки, не открывай дискорд", "", ""),
    ("room", "Открой дискорд", "", ""),
    ("near", "Окей, открой диспетчер задач", "", ""),
    ("other", "Аки, открой диск", "", ""),
)


def which(engine, command):
    if not command:
        return "", set()
    parts = engine.split_sequence(command, "voice")
    if len(parts) != 1:
        return "chain", set()
    skill, match = engine.match(parts[0])
    if not skill:
        return "", set()
    apps = names_for(match[1]) if skill.name in ("app", "desk_switch") else set()
    return skill.name, apps


def assess(engine, profile, result, read, expected, target):
    uncertain = False
    try:
        command = profile.authorize(result)
    except VoiceError as exc:
        if exc.code != "UNCLEAR":
            return exc.code
        uncertain = True
        command = activate(profile.wake_text(result))
    if not command:
        return "no_name"
    if not uncertain:
        command = result.get("discord_command") or command
    steps = []
    offer = review(
        engine, command, uncertain=uncertain, named=True, read=read, step=steps.append
    )
    if "GIGA_FAIL" in steps:
        raise RuntimeError("Check the GigaAM files before measuring proposals.")
    if uncertain and not offer:
        return "unclear"
    skill, names = which(engine, offer.command if offer else command)
    if not expected:
        if skill in ("place_Taskmgr.exe", "sleep", "time") or names & {
            "discord",
            "steam",
        }:
            return "unexpected_proposal" if offer else "unexpected_target"
        return "no_test_target"
    if not skill:
        return "unknown"
    if skill != expected:
        return "wrong_handler"
    if target and target not in names:
        return "wrong_argument"
    return "proposal" if offer else "matched"


def check(root, speakers, *, any_voice=False, okay=False):
    def offline(*args, **kwargs):
        raise AssertionError("Network access during the test")

    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        patch("socket.socket.connect", offline),
        patch("socket.getaddrinfo", offline),
    ):
        db.set("verify", not any_voice)
        db.set("okay", okay)
        engine = create(db, desktop=Mock())
        engine.ai = None
        v = Voice(db, None, None, None)
        v.root = v.rec.root = root
        v.builtin = root / "v4_ru.pt"
        second = Dictation(root)
        detector = vad(root)

        def audio(text):
            samples = np.pad(resample(v.render(text), 24000), (3200, 24000))
            detector.reset()
            for i in range(0, len(samples) - 511, 512):
                detector.accept_waveform(samples[i : i + 512])
            if detector.empty():
                return None
            data = np.array(detector.front.samples, dtype="f")
            detector.pop()
            return data if detector.empty() else None

        positive, control, alias = Counter(), Counter(), Counter()
        for speaker in speakers:
            db.set("speaker", speaker)
            profile = Profile(db)
            if any_voice:
                profile.load = Mock(
                    side_effect=AssertionError("Unexpected profile read")
                )
            else:
                pair = references(
                    [
                        sample_vectors(v.recognize(audio(text), "enroll"))
                        for text in ENROLLMENT
                    ]
                )
                profile.load = lambda noisy=False, pair=pair: pair[int(noisy)]
            for case, text, expected, target in CASES:
                # Explicit opt-in makes "Окей" a valid trigger. Keep these
                # results separate from the six ordinary "Аки" requests.
                if case == "near" and okay:
                    expected = "place_Taskmgr.exe"
                x = audio(text)
                outcome = (
                    "vad"
                    if x is None
                    else assess(
                        engine,
                        profile,
                        v.recognize(x, "continuous"),
                        lambda x=x: second.text(x),
                        expected,
                        target,
                    )
                )
                if case == "near" and okay:
                    alias[outcome] += 1
                else:
                    (positive if expected else control)[outcome] += 1
                print(speaker, case, outcome, flush=True)
            if any_voice:
                profile.load.assert_not_called()
        assert not engine.desktop.mock_calls
        if okay:
            print("Explicit alias", dict(alias))
        print("Synthetic target selection only", dict(positive))
        print("Controls (only the tested targets)", dict(control))
        if control["unexpected_target"] or control["unexpected_proposal"]:
            raise AssertionError("Inspect unexpected target on a control")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--voices", choices=VOICES, nargs="+", default=VOICES)
    parser.add_argument(
        "--any-voice",
        action="store_true",
        help="Disable speaker comparison only in the isolated test database.",
    )
    parser.add_argument(
        "--okay",
        action="store_true",
        help="Test the explicit opt-in activation by Окей separately.",
    )
    args = parser.parse_args()
    check(args.root, args.voices, any_voice=args.any_voice, okay=args.okay)
