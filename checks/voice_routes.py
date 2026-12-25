"""Synthetic speech through both Qt microphone controls using a private PCM source."""

import os
import re
import sys
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from aki.profile import references, sample_vectors
from aki.storage import Store
from checks.pcm_input import callback_driver
from aki.voice import resample, vad
from checks.wake_pipeline import ENROLLMENT


def blocks(data):
    for pos in range(0, len(data) - 511, 512):
        yield data[pos : pos + 512, None], False
    # The device stays connected until the user actually switches listening off.
    silence = np.zeros((512, 1), dtype="f")
    while True:
        yield silence, False


def warm_review(voice):
    # Measure cold initialization separately, outside the request deadline.
    elapsed = voice.pool.backends["giga"].warmup()
    print(f"GigaAM load and warmup {elapsed:.0f} ms", flush=True)


def verify(root, review=False, *, warmup=False):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        db.set("speaker", "aidar")
        db.set("speak", False)
        w = Window(db, boot=False)
        w.show()
        v = w.voice
        v.root = v.rec.root = v.pool.root = root
        db.set("stt_primary", "vosk")
        v.builtin = root / "v4_ru.pt"
        w.transcripts.rec.root = root
        detector = vad(root)

        def say(text):
            return np.pad(resample(v.render(text), 24000), (2400, 24000))

        def reference(text):
            data = say(text)
            detector.reset()
            for i in range(0, len(data) - 511, 512):
                detector.accept_waveform(data[i : i + 512])
            assert not detector.empty()
            audio = np.array(detector.front.samples, dtype="f")
            detector.pop()
            return sample_vectors(v.rec.decode(audio, enrollment=True))

        pair = references([reference(text) for text in ENROLLMENT])
        w.profile.path.touch()
        w.profile.load = lambda noisy=False: pair[int(noisy)]
        w.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen"))
        w.engine.desktop.app = Mock(return_value="Notepad")
        driver, stream = callback_driver()
        trials = [
            ("ONCE", ["Который час?"], "CLOCK"),
            ("ONCE", ["Открой Блокнот"], "APP"),
            ("ONCE", ["Открой Диспетчер задач"], "TASKMGR"),
            ("CONTINUOUS", ["Аки, который час?"], "CLOCK"),
            ("CONTINUOUS", ["Аки", "Который час?"], "CLOCK"),
        ]
        with (
            patch.dict(sys.modules, sounddevice=driver),
            patch("aki.places.launch", return_value="Task Manager") as task,
            patch("aki.voice.denied", return_value=False),
            patch("aki.audio_status.denied", return_value=False),
        ):
            for i, (mode, parts, route) in enumerate(trials, 1):
                data = np.concatenate([say(t) for t in parts])
                stream.read.side_effect = blocks(data)
                # Synthetic trials can run faster than the duplicate guard.
                w.recent_voice = ("", 0)
                db.remove("diagnostic")
                background = mode == "CONTINUOUS"
                stopped = False
                (w.background_button if background else w.mic_button).click()
                end = time.monotonic() + 20
                while time.monotonic() < end:
                    app.processEvents()
                    if background and not stopped and w.turn == i and not w.busy:
                        assert w.microphone == "continuous" and v.capture.is_alive()
                        w.background_button.click()
                        stopped = True
                    if (
                        w.microphone == "off"
                        and not w.busy
                        and not (v.capture and v.capture.is_alive())
                    ):
                        app.processEvents()
                        if not w.busy:
                            break
                    time.sleep(0.005)
                else:
                    w.hard_mute()
                    if v.capture:
                        v.capture.join(5)
                    codes = [row[1] for row in reversed(db.rows("diagnostic"))]
                    raise TimeoutError(
                        f"Qt {i} {route} did not finish: {codes} {v.stats}"
                    )
                codes = [row[1] for row in reversed(db.rows("diagnostic"))]
                print("Qt", i, route, *codes, flush=True)
                assert w.turn == i and not w.busy and w.microphone == "off"
                assert mode in codes and "ASR_FAIL" not in codes
                assert route in codes and "VERIFIED" in codes and "DONE" in codes
                assert ("WAIT" in codes) == (len(parts) == 2)
                if background:
                    assert stopped and db.get("hard_mute")
                    assert ("NAME" if len(parts) == 1 else "WAIT") in codes
                    assert "MIC_OFF" in codes and "INPUT_END" in codes
            task.assert_called_once_with("Taskmgr.exe")
            w.engine.desktop.app.assert_called_once_with("блокнот")
            if review:
                # Use a separately enrolled synthetic voice with a known Vosk
                # mishearing. Keep real ASR, speaker gate, Qt and dispatcher.
                db.set("speaker", "baya")
                pair = references([reference(text) for text in ENROLLMENT])
                data = say("Аки, открой ви пи эн")
                stream.read.side_effect = blocks(data)
                db.remove("diagnostic")
                w.command_giga.click()
                if warmup:
                    warm_review(v)
                w.background_button.click()
                end = time.monotonic() + 30
                try:
                    while time.monotonic() < end:
                        app.processEvents()
                        if w.voice_offer:
                            assert w.turn == len(trials)
                            assert task.call_count == 1
                            # GigaAM can spell VPN with either alphabet. Verify the
                            # exact displayed destination before the simulated consent.
                            prompt = w.voice_offer.text()
                            shown = re.fullmatch(
                                r"Имеется в виду «([^«»]+)»[?]", prompt
                            )
                            assert shown, prompt
                            skill, _ = w.engine.match(shown[1])
                            assert skill and skill.name == "place_network-vpn", prompt
                            w.voice_offer.button(QMessageBox.Yes).click()
                        if w.turn == len(trials) + 1 and not w.busy:
                            break
                        time.sleep(0.005)
                finally:
                    w.hard_mute()
                    if v.capture:
                        v.capture.join(5)
                    app.processEvents()
                codes = [row[1] for row in reversed(db.rows("diagnostic"))]
                print("Qt review", *codes, flush=True)
                assert {"VERIFIED", "GIGA_CHECK", "GIGA_PROPOSAL", "DONE"} <= set(codes)
                task.assert_called_with("network-vpn")
                assert task.call_count == 2
                w.engine.desktop.app.assert_called_once_with("блокнот")
            w.engine.ai.load.assert_not_called()
        w.close()
        print("PASS synthetic Silero, VAD, Vosk, WeSpeaker, Qt. No live microphone.")


if __name__ == "__main__":
    verify(
        Path(sys.argv[1]), "--review" in sys.argv[2:], warmup="--warmup" in sys.argv[2:]
    )
