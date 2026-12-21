"""Measure two-part wake requests through the Qt button, with a silent fake driver."""

import os
import sys
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from aki.profile import references, sample_vectors
from aki.storage import Store
from aki.voice import resample, vad
from checks.voice_timing import segment
from checks.wake_pipeline import ENROLLMENT, VOICES


def blocks(samples, drained):
    for start in range(0, len(samples) - 511, 512):
        yield samples[start : start + 512, None], False
    drained.set()
    # Remain connected until the UI switches the input off.
    import time

    while True:
        time.sleep(0.032)
        yield np.zeros((512, 1), dtype="f"), False


def trial(app, window, stream, data):
    from PySide6.QtTest import QTest

    drained = Event()
    stream.read.side_effect = blocks(data, drained)
    window.recent_voice = ("", 0)
    window.db.remove("diagnostic")
    window.submit.reset_mock()
    window.background_button.click()
    deadline = monotonic() + 30
    try:
        while not drained.is_set():
            if monotonic() >= deadline:
                raise TimeoutError("Synthetic input was not consumed")
            QTest.qWait(10)
        # Reading the last silent block happens after both synchronous Vosk
        # decisions. Drain queued voice_step and submit events before muting.
        app.processEvents()
        app.processEvents()
    finally:
        window.hard_mute()
        thread = window.voice.capture
        if thread:
            thread.join(5)
            assert not thread.is_alive()
        app.processEvents()
    codes = [row[1] for row in reversed(window.db.rows("diagnostic"))]
    assert "CONTINUOUS" in codes and "INPUT_END" in codes and "ASR_FAIL" not in codes
    assert window.submit.call_count <= 1
    if window.submit.called:
        command, source = window.submit.call_args.args
        gate = "VERIFIED" if window.db.get("verify", True) else "ANY"
        assert source == "voice" and gate in codes
        skill, _ = window.engine.match(command)
        return codes, skill.name if skill else "unknown"
    return codes, None


def check(models, speakers, *, any_voice=False, long_question=False):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        db.set("speak", False)
        db.set("verify", True)
        window = Window(db, boot=False)
        window.show()
        window.submit = Mock()
        window.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen"))
        voice = window.voice
        voice.root = voice.rec.root = models
        voice.builtin = models / "v4_ru.pt"
        detector = vad(models)

        def say(text):
            return np.pad(resample(voice.render(text), 24000), (2400, 24000))

        def enroll(text):
            x, _ = segment(detector, say(text))
            return sample_vectors(voice.rec.decode(x, enrollment=True))

        driver = MagicMock()
        driver.query_devices.return_value = {"default_samplerate": 16000}
        stream = driver.InputStream.return_value.__enter__.return_value
        if any_voice:
            window.any_voice.click()
            assert not db.get("verify", True)
            window.profile.load = Mock(
                side_effect=AssertionError("Unexpected profile read")
            )
        else:
            window.profile.path.touch()
        totals = Counter()
        try:
            with (
                patch.dict(sys.modules, sounddevice=driver),
                patch("aki.voice.denied", return_value=False),
                patch("aki.audio_status.denied", return_value=False),
            ):
                for speaker in speakers:
                    db.set("speaker", speaker)
                    if not any_voice:
                        pair = references([enroll(text) for text in ENROLLMENT])
                        window.profile.load = lambda noisy=False, ref=pair: ref[
                            int(noisy)
                        ]
                    question = say(
                        "Скажи сколько сейчас времени?"
                        if long_question
                        else "Который час?"
                    )
                    for key, prefix in [
                        ("wake", "Аки"),
                        ("okay", "Окей"),
                        ("room", ""),
                    ]:
                        data = (
                            np.concatenate([say(prefix), question])
                            if prefix
                            else question
                        )
                        codes, route = trial(app, window, stream, data)
                        print(speaker, key, route or "-", *codes, flush=True)
                        if key == "wake":
                            totals["wait"] += "WAIT" in codes
                            totals["verified"] += "VERIFIED" in codes
                            totals["any"] += "ANY" in codes
                            totals["time"] += route == "time"
                            if route:
                                assert "WAIT" in codes and codes.count("ASR") == 2
                        else:
                            totals["controls"] += 1
                            totals["false_wake"] += "WAIT" in codes
                            totals["false_submit"] += bool(route)
                window.engine.ai.load.assert_not_called()
                if any_voice:
                    window.profile.load.assert_not_called()
                print("Synthetic two-part requests", dict(totals), flush=True)
                assert not totals["false_wake"] and not totals["false_submit"]
        finally:
            window.quit()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("--voices", choices=VOICES, nargs="+", default=VOICES)
    parser.add_argument(
        "--any-voice",
        action="store_true",
        help="Use the UI toggle in a temporary profile",
    )
    parser.add_argument("--long-question", action="store_true")
    args = parser.parse_args()
    check(
        args.models,
        args.voices,
        any_voice=args.any_voice,
        long_question=args.long_question,
    )
