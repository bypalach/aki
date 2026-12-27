"""Feed a timed, synthetic hot-plug sequence through Qt. No live I/O or actions."""

import argparse
import os
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

import numpy as np

from aki.profile import references, sample_vectors
from aki.storage import Store
from aki.voice import resample, vad
from checks.pcm_input import callback_driver
from checks.voice_timing import segment
from checks.wake_pipeline import ENROLLMENT

RATES = (16000, 44100, 48000)


def simulated_input(waves, unplug):
    """Mono, stereo-only, stereo-only. A missing callback triggers the real timeout."""
    driver, stream = callback_driver()
    start_stream = driver.InputStream.side_effect
    opens = []

    def query(index=None, kind=None):
        device = {
            "name": "AKI simulated",
            "max_input_channels": 2,
            "max_output_channels": 0,
            "default_samplerate": RATES[min(len(opens), 2)],
        }
        return device if kind else [device]

    def open_input(*, samplerate, channels, **options):
        index = len(opens)
        assert index < len(RATES) and samplerate == RATES[index]
        if index and channels == 1:
            raise OSError("Stereo only")
        assert channels == (2 if index else 1)
        opens.append(samplerate)
        pcm = resample(waves[index], 16000, samplerate)
        # The left channel alone contains no speech.
        data = np.column_stack((np.zeros_like(pcm), pcm)) if index else pcm[:, None]
        position = 0

        def read(size):
            nonlocal position
            if unplug[index].is_set():
                raise OSError("Simulated loss of callbacks")
            packet = np.zeros((size, channels), dtype="f")
            piece = data[position : position + size]
            packet[: len(piece)] = piece
            position += size
            return packet, False

        stream.read = read
        return start_stream(samplerate=samplerate, **options)

    driver.query_devices.side_effect = query
    driver.InputStream.side_effect = open_input
    return driver, opens


def verify(models):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        patch("aki.voice.model_root", return_value=models),
        patch("aki.voice.denied", return_value=False),
        patch("aki.audio_status.denied", return_value=False),
    ):
        db.set("verify", True)
        db.set("speak", False)
        db.set("speaker", "aidar")
        db.set("stt_primary", "vosk")
        db.set("mode", "Игровой")
        w = Window(db, boot=False)
        w.submit = Mock()
        w.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen"))
        w.show()
        v = w.voice
        v.builtin = models / "v4_ru.pt"
        detector = vad(models)

        def say(text):
            return np.pad(resample(v.render(text), 24000), (2400, 24000))

        def reference(text):
            audio, _ = segment(detector, say(text))
            return sample_vectors(v.rec.decode(audio, enrollment=True))

        def wait(condition):
            deadline = monotonic() + 30
            while monotonic() < deadline:
                app.processEvents()
                if condition():
                    return
                sleep(0.01)
            raise TimeoutError((opens, w.last_voice_step, v.stats))

        try:
            pair = references([reference(text) for text in ENROLLMENT])
            w.profile.path.touch()
            w.profile.load = lambda noisy=False: pair[int(noisy)]
            unplug = [Event() for _ in RATES]
            waves = [say(t) for t in ("Аки", "Который час?", "Аки, который час?")]
            driver, opens = simulated_input(waves, unplug)
            db.remove("diagnostic")
            with patch.dict(sys.modules, sounddevice=driver):
                w.background_button.click()
                try:
                    for i, code in enumerate(("WAIT", "NO_NAME")):
                        wait(lambda expected=code: w.last_voice_step == expected)
                        assert opens == list(RATES[: i + 1])
                        w.submit.assert_not_called()
                        print(opens[-1], code, flush=True)
                        unplug[i].set()
                    wait(lambda: w.submit.called)
                    assert opens == list(RATES)
                    assert w.microphone == "continuous" and v.capture.is_alive()
                finally:
                    w.hard_mute()
                    if v.capture:
                        v.capture.join(10)
                        assert not v.capture.is_alive()
                    app.processEvents()
            events = [row[1] for row in reversed(db.rows("diagnostic"))]
            print(opens[-1], *events, flush=True)
            assert events.count("MISSING") == 2 and events.count("WAIT") == 1
            assert events.count("ASR") == 3 and events.count("VERIFIED") == 1
            assert "ASR_FAIL" not in events and "INPUT_GAP" not in events
            assert not v.stats.lost and not v.stats.dropped_segments
            w.submit.assert_called_once()
            command, origin = w.submit.call_args.args
            skill, _ = w.engine.match(command)
            assert origin == "voice" and skill and skill.name == "time"
            assert db.get("hard_mute") and w.microphone == "off"
        finally:
            w.quit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    verify(parser.parse_args().models)
