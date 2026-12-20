"""Synthetic speech through the Qt microphone button using a private PCM source."""

import os
import sys
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from aki.profile import references, sample_vectors
from aki.storage import Store
from aki.voice import resample, vad
from checks.wake_pipeline import ENROLLMENT


def verify(root):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        db.set("speaker", "aidar")
        db.set("speak", False)
        w = Window(db, boot=False)
        w.show()
        v = w.voice
        v.root = v.rec.root = root
        v.builtin = root / "v4_ru.pt"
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
        driver = MagicMock()
        driver.query_devices.return_value = {"default_samplerate": 16000}
        stream = driver.InputStream.return_value.__enter__.return_value
        trials = [
            (["Который час?"], "CLOCK"),
            (["Открой Блокнот"], "APP"),
            (["Открой Диспетчер задач"], "TASKMGR"),
            (["Аки, который час?"], "CLOCK"),
            (["Аки", "Который час?"], "CLOCK"),
        ]
        with (
            patch.dict(sys.modules, sounddevice=driver),
            patch("aki.places.launch", return_value="Task Manager") as task,
            patch("aki.voice.denied", return_value=False),
            patch("aki.audio_status.denied", return_value=False),
        ):
            for i, (parts, route) in enumerate(trials, 1):
                data = np.concatenate([say(t) for t in parts])
                stream.read.side_effect = iter(
                    (data[pos : pos + 512, None], False)
                    for pos in range(0, len(data) - 511, 512)
                )
                db.remove("diagnostic")
                w.mic_button.click()
                end = time.monotonic() + 20
                while time.monotonic() < end:
                    app.processEvents()
                    if (
                        w.microphone == "off"
                        and not w.busy
                        and not v.capture.is_alive()
                    ):
                        app.processEvents()
                        if not w.busy:
                            break
                    time.sleep(0.005)
                codes = [row[1] for row in reversed(db.rows("diagnostic"))]
                print("Qt", i, route, *codes, flush=True)
                assert route in codes and "VERIFIED" in codes and "DONE" in codes
                assert ("WAIT" in codes) == (len(parts) == 2)
            task.assert_called_once_with("Taskmgr.exe")
            w.engine.desktop.app.assert_called_once_with("блокнот")
            w.engine.ai.load.assert_not_called()
        w.close()
        print("PASS synthetic Silero, VAD, Vosk, WeSpeaker, Qt. No live microphone.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
