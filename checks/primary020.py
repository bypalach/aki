"""Check real local STT on both Qt routes with no Vosk weights, actions or live audio."""

import argparse
import os
import sys
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import Mock, patch

import numpy as np

from aki.profile import references, sample_vectors
from aki.speech import wake
from aki.speech.recognition import voiced_frames
from aki.storage import Store
from aki.voice import resample, vad
from checks.pcm_input import callback_driver
from checks.voice_routes import blocks
from checks.voice_timing import endpoint, segment
from checks.wake_pipeline import ENROLLMENT


def trial(app, w, stream, data, *, continuous, allow_prompt=False):
    start = []
    stop = []
    source = blocks(data)

    def read(_):
        if not start:
            start.append(monotonic())
        return next(source)

    def submitted(*_):
        stop.append(monotonic())

    stream.read.side_effect = read
    w.submit = Mock(side_effect=submitted)
    w.db.remove("diagnostic")
    w.recent_voice = ("", 0)
    refused = {
        "NO_NAME",
        "ASR_TIMEOUT",
        "ASR_EMPTY",
        "MISMATCH",
        "UNCLEAR",
        "ASR_FAIL",
        "SHORT",
        "PROFILE",
        "PACK",
        "CLARIFY",
    }
    try:
        button = w.background_button if continuous else w.mic_button
        button.click()
        end = monotonic() + 35
        while monotonic() < end:
            app.processEvents()
            if w.voice_offer is not None:
                from PySide6.QtWidgets import QMessageBox

                prompt = w.voice_offer.text()
                w.submit.assert_not_called()
                assert allow_prompt and "«" in prompt and "»" in prompt, prompt
                shown = prompt.split("«", 1)[1].split("»", 1)[0]
                skill, _ = w.engine.match(shown)
                assert skill and skill.name == "time", prompt
                w.voice_offer.button(QMessageBox.Yes).click()
            if stop or w.last_voice_step in refused:
                break
            sleep(0.005)
        else:
            raise TimeoutError("No terminal event for this isolated input")
    finally:
        w.hard_mute()
        if w.voice.capture:
            w.voice.capture.join(15)
            assert not w.voice.capture.is_alive()
        app.processEvents()
    events = [row[1] for row in reversed(w.db.rows("diagnostic"))]
    assert start and "ASR" in events and "STT_FALLBACK" not in events, events
    if not w.submit.called:
        return None, None, events
    w.submit.assert_called_once()
    command, origin = w.submit.call_args.args
    assert origin == "voice" and "VERIFIED" in events
    skill, _ = w.engine.match(command)
    elapsed = round((stop[0] - start[0] - endpoint(data) / 16000) * 1000)
    return skill.name if skill else "unknown", elapsed, events


def check(models, key, *, long_question=False, owner="aidar", personalized=False):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    driver, stream = callback_driver()
    with (
        ExitStack() as hooks,
        TemporaryDirectory() as folder,
        closing(Store(folder)) as db,
        patch("aki.voice.model_root", return_value=models),
        patch.dict(sys.modules, sounddevice=driver),
        patch("aki.voice.denied", return_value=False),
        patch("aki.audio_status.denied", return_value=False),
    ):
        db.set("stt_primary", key)
        db.set("verify", True)
        db.set("speak", False)
        db.set("speaker", owner)
        w = Window(db, boot=False)
        w.show()
        voice = w.voice
        voice.builtin = models / "v4_ru.pt"
        voice.rec.decode = Mock(side_effect=AssertionError("Unexpected Vosk use"))
        w.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen use"))
        try:
            if voice.pool.available() != [key]:
                raise ValueError(
                    "Use a separate folder containing only the selected STT, VAD, WeSpeaker and Silero TTS."
                )
            detector = vad(models)

            def say(text):
                return np.pad(resample(voice.render(text), 24000), (2400, 24000))

            def enroll(text):
                x, _ = segment(detector, say(text))
                result = {}
                voice.rec.identify(x, result, enrollment=True, frames=voiced_frames(x))
                return sample_vectors(result)

            pair = references([enroll(text) for text in ENROLLMENT])
            w.profile.path.touch()
            w.profile.load = lambda noisy=False: pair[int(noisy)]
            question = (
                "Скажи сколько сейчас времени?" if long_question else "Который час?"
            )
            addressed = "Аки, " + question.lower()
            manual = say(question)
            named = say(addressed)
            if personalized:
                # Exercise the normal feature extractor and endpoint, substituting
                # only the Windows DPAPI read in this isolated Linux-compatible run.
                names = [
                    say(t)
                    for t in (
                        "Аки",
                        "Аки?",
                        "Аки.",
                        "Аки!",
                        "Аки",
                        "Аки?",
                        "Аки.",
                        "Аки",
                        "Аки!",
                        "Аки",
                    )
                ]
                lengths, vectors, threshold = wake._prepare(names)
                profile = lengths, vectors, round(threshold, 2)
                hooks.enter_context(patch.object(wake, "_load", return_value=profile))
                db.set(wake.KEY, "synthetic")
                print(
                    "distinct synthetic enrollment clips",
                    len({x.tobytes() for x in names}),
                    "threshold",
                    profile[2],
                    flush=True,
                )
            db.set("speaker", "baya" if owner == "aidar" else "aidar")
            other = say(addressed)
            original = voice.recognize

            def observed(*args, **kwargs):
                result = original(*args, **kwargs)
                print(
                    key,
                    repr(result.get("text")),
                    "speaker_frames",
                    result.get("spk_frames", "<65"),
                    flush=True,
                )
                return result

            voice.recognize = observed
            print(key, "warmup_ms", voice.pool.warmup(key), flush=True)
            checks = (
                ("manual", manual, False, "time", "VERIFIED"),
                ("named", named, True, "time", "NAME"),
                ("unaddressed", manual, True, None, "NO_NAME"),
                ("other", other, True, None, "MISMATCH"),
            )
            outcomes = []
            for label, data, continuous, expected, gate in checks:
                route, delay, events = trial(
                    app,
                    w,
                    stream,
                    data,
                    continuous=continuous,
                    allow_prompt=personalized and label == "named",
                )
                print(key, label, route, delay, *events, flush=True)
                if label == "named" and personalized and "ACOUSTIC" in events:
                    assert "WAKE_CANDIDATE" in events and "VERIFIED" in events
                    gate = "ACOUSTIC"
                outcomes.append(route == expected and gate in events)
            voice.rec.decode.assert_not_called()
            w.engine.ai.load.assert_not_called()
            print("Passed", sum(outcomes), "/", len(outcomes), flush=True)
            assert all(outcomes), outcomes
        finally:
            w.quit()
            voice.pool.unload()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("key", choices=["giga", "small", "medium", "large-v3-turbo"])
    parser.add_argument("--long-question", action="store_true")
    parser.add_argument("--owner", choices=["aidar", "baya"], default="aidar")
    parser.add_argument("--personalized", action="store_true")
    args = parser.parse_args()
    check(
        args.models.resolve(),
        args.key,
        long_question=args.long_question,
        owner=args.owner,
        personalized=args.personalized,
    )
