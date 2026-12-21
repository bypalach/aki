"""Check synthetic voice targets without invoking a skill, opening files or changing devices.

The default run uses only the command registry. Pass a model directory to test
the same cases with synthetic audio and the normal speaker/confidence checks.
"""

from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple
from unittest.mock import Mock, patch

import numpy as np

from aki.assistant import create
from aki.basic import number
from aki.command_speech import review
from aki.core import Clarify, activate
from aki.files import spoken_name, voice_read_path
from aki.listening import output_id
from aki.profile import Profile, VoiceError, references, sample_vectors
from aki.storage import Store
from aki.voice import Voice, resample, vad
from checks.wake_pipeline import ENROLLMENT, VOICES


class Endpoint(NamedTuple):
    id: str
    FriendlyName: str


# Simulate two different Windows devices. Silero has a separate PortAudio ID space.
DEVICES = (Endpoint("desk", "Speakers"), Endpoint("usb", "USB Headphones"))


@dataclass(frozen=True)
class Case:
    label: str
    phrase: str
    handler: str = ""
    target: object = None


CASES = (
    Case("phones", "Аки, переключи звук на наушники", "named_output", "usb"),
    Case("speakers", "Аки, переключи звук на колонки", "named_output", "desk"),
    Case("windows", "Аки, переключи звук на устройство два", "system_output", "usb"),
    Case("silero", "Аки, вывод голоса ноль", "output", 0),
    Case("volume", "Аки, громкость на сорок два процента", "volume", 42),
    Case("brightness", "Аки, яркость семьдесят процентов", "brightness", 70),
    Case("size", "Аки, размер файла план точка текст", "file_info", ("план.txt", "")),
    Case(
        "words",
        "Аки, сколько слов в файле итог точка ворд",
        "file_words",
        ("итог.docx", ""),
    ),
    Case(
        "read",
        "Аки, прочитай файл план точка текст в папке архив",
        "document",
        ("прочитай", "план.txt", "архив"),
    ),
    Case("room", "Поставь громкость на сорок процентов"),
    Case("near", "Окей, переключи звук на наушники"),
    Case("negative", "Аки, не открывай файл план точка текст"),
)


def argument(handler, match, devices=DEVICES):
    """Compare the argument itself. Never call skill.prepare or touch a real path."""
    if handler == "named_output":
        return output_id(devices, match[1]).id
    if handler == "system_output":
        if match[1]:
            index = number(match[1]) - 1  # Windows lists from one.
            if 0 <= index < len(devices):
                return devices[index].id
        return None
    if handler in ("output", "brightness", "volume"):
        return number(match[1])
    if handler in ("file_info", "file_words", "document"):
        text = match[2 if handler == "document" else 1]
        if handler == "document" and match[1] == "прочитай":
            text = voice_read_path(text)
        name, _, folder = text.partition(" в папке ")
        parts = spoken_name(name), folder
        return (match[1], *parts) if handler == "document" else parts
    raise ValueError("Unsupported test handler")


def classify(engine, command, case):
    if not command:
        return "no_name"
    parts = engine.split_sequence(command, "voice")
    if len(parts) != 1:
        return "chain"
    skill, match = engine.match(parts[0])
    if not skill:
        return "unknown"
    if skill.name != case.handler:
        return "wrong_handler"
    try:
        value = argument(skill.name, match)
    except (Clarify, ValueError):
        return "unresolved"
    if value is None:
        return "unresolved"
    return "matched" if value == case.target else "wrong_argument"


def assess(engine, profile, case, result, read=None):
    uncertain = False
    try:
        command = profile.authorize(result)
    except VoiceError as exc:
        if exc.code != "UNCLEAR":
            return exc.code
        command = activate(profile.wake_text(result))
        uncertain = True
    if not command:
        return "no_name"
    if not uncertain:
        command = result.get("discord_command") or command
    if read is not None:
        steps = []
        offer = review(
            engine,
            command,
            uncertain=uncertain,
            named=True,
            read=read,
            step=steps.append,
        )
        if "GIGA_FAIL" in steps:
            raise RuntimeError("GigaAM failed during the test")
        if offer:
            return "proposal_" + classify(engine, offer.command, case)
    return "unclear" if uncertain else classify(engine, command, case)


def samples(db, root, speakers, second_pass):
    voice = Voice(db, None, None, None)
    voice.root = voice.rec.root = root
    voice.builtin = root / "v4_ru.pt"
    detector = vad(root)
    if second_pass:
        from aki.dictation import Dictation

        second = Dictation(root)

    def audio(text):
        data = np.pad(resample(voice.render(text), 24000), (3200, 24000))
        detector.reset()
        for i in range(0, len(data) - 511, 512):
            detector.accept_waveform(data[i : i + 512])
        if detector.empty():
            return None
        x = np.array(detector.front.samples, dtype="f")
        detector.pop()
        return x if detector.empty() else None

    for speaker in speakers:
        db.set("speaker", speaker)
        vectors = []
        for text in ENROLLMENT:
            x = audio(text)
            if x is None:
                raise RuntimeError(f"VAD failed on synthetic enrollment for {speaker}")
            vectors.append(sample_vectors(voice.recognize(x, "enroll")))
        pair = references(vectors)
        profile = Profile(db)
        profile.load = lambda noisy=False, pair=pair: pair[int(noisy)]
        for case in CASES:
            x = audio(case.phrase)
            result = voice.recognize(x, "continuous") if x is not None else None
            read = (lambda x=x: second.text(x)) if second_pass else None
            yield speaker, case, profile, result, read


def check(root=None, speakers=VOICES, second_pass=False):
    def offline(*args, **kwargs):
        raise AssertionError("Unexpected network access")

    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        patch("socket.socket.connect", offline),
        patch("socket.getaddrinfo", offline),
    ):
        engine = create(db, desktop=Mock())
        engine.ai = None
        counts, controls = Counter(), Counter()
        if root:
            for speaker, case, profile, result, read in samples(
                db, root, speakers, second_pass
            ):
                outcome = (
                    "vad"
                    if result is None
                    else assess(engine, profile, case, result, read)
                )
                (counts if case.handler else controls)[outcome] += 1
                print(speaker, case.label, outcome, flush=True)
        else:
            for case in CASES:
                outcome = classify(engine, activate(case.phrase), case)
                (counts if case.handler else controls)[outcome] += 1
                print("text", case.label, outcome)
            if counts["matched"] != counts.total():
                raise AssertionError("Registry target mismatch")
        assert not engine.desktop.mock_calls
        print("Targets", dict(counts), "total", counts.total())
        print("Controls", dict(controls), "total", controls.total())
        if set(controls) - {
            "no_name",
            "unknown",
            "vad",
            "unclear",
            "SHORT",
            "MISMATCH",
        }:
            raise AssertionError("Check an unexpected handler or proposal on a control")
        return counts, controls


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?")
    parser.add_argument("--voices", choices=VOICES, nargs="+", default=VOICES)
    parser.add_argument(
        "--review",
        action="store_true",
        help="Use installed GigaAM for optional proposals",
    )
    args = parser.parse_args()
    check(args.root, args.voices, args.review)
