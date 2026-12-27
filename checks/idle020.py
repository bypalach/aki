"""Measure the listening Qt window with timed, synthetic PCM, without dispatch."""

import argparse
import json
import os
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, process_time
from unittest.mock import Mock, patch

import numpy as np
import psutil

from aki.profile import WESPEAKER_DIM
from aki.speech import wake
from aki.speech.capture import RATE
from aki.speech.endpoint import Endpoint
from aki.storage import Store
from checks.pcm_input import callback_driver
from checks.soak020 import CALIBRATION
from checks.wake020 import synth


def verify(root, seconds, *, warm, display, mode):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from aki.art import STYLE
    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    templates = wake._prepare([synth("ru+m3", n, "Аки") for n in CALIBRATION])
    driver, stream = callback_driver()
    received = consumed = 0
    accept = Endpoint.accept_waveform

    def count_after_vad(detector, x):
        nonlocal consumed
        result = accept(detector, x)
        consumed += len(x)
        return result

    def silence(size):
        nonlocal received
        received += size
        return np.zeros((size, 1), dtype="f"), False

    # A Mock retaining every read would bias the RSS measurement.
    stream.read = silence
    process = psutil.Process()
    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        patch.dict(sys.modules, sounddevice=driver),
        patch.object(Endpoint, "accept_waveform", count_after_vad),
        patch("aki.voice.denied", return_value=False),
        patch("aki.audio_status.denied", return_value=False),
        patch.object(wake, "_load", return_value=templates) as profile,
    ):
        db.set("mode", mode)
        db.set("stt_primary", "vosk")
        db.set("speak", False)
        db.set("anim", display != "static")
        db.set("verify", True)
        db.set(wake.KEY, "synthetic")
        w = Window(db, boot=False)
        v = w.voice
        v.root = v.rec.root = v.pool.root = root
        w.submit = Mock()
        w.profile.path.touch()
        reference = np.eye(1, WESPEAKER_DIM, dtype="f")[0]
        w.profile.load = lambda noisy=False: reference
        w.show()

        def wait(ms):
            loop = QEventLoop()
            QTimer.singleShot(ms, loop, loop.quit)
            loop.exec()

        try:
            if warm:
                sample = synth("ru+m3", 145, "Скажи сколько сейчас времени")
                v.rec.decode(sample, identify=False, check_name=False)
                with v.rec.guard:
                    v.rec.embed(sample, {}, frames=len(sample) // 160)
                assert v.rec.model is not None and v.rec.extractor is not None
            w.background_button.click()
            start = monotonic()
            while not received and monotonic() - start < 20:
                wait(100)
            if display == "hidden":
                w.hide()
            wait(3000)
            assert w.microphone == "continuous" and received > 0
            assert profile.called and v.capture.is_alive()
            rss = [process.memory_info().rss]
            before = consumed
            assert before > 0 and abs(received - before) <= RATE / 4
            start, cpu = monotonic(), process_time()
            for _ in range(seconds):
                wait(1000)
                rss.append(process.memory_info().rss)
                assert w.microphone == "continuous" and v.capture.is_alive()
            elapsed, used = monotonic() - start, process_time() - cpu
            processed = (consumed - before) / RATE
            assert abs(received - consumed) <= RATE / 4
            assert abs(processed - elapsed) < 0.25
            assert not v.stats.lost and not v.stats.dropped_segments
            assert not v.stats.segment and not w.submit.called and w.turn == 0
            assert driver.InputStream.call_count == 1
            return {
                "warm": warm,
                "mode": mode,
                "display": display,
                "elapsed_s": round(elapsed, 3),
                "audio_s": processed,
                "cpu_one_core_pct": round(100 * used / elapsed, 3),
                "rss_bytes": {"start": rss[0], "max": max(rss), "end": rss[-1]},
                "lost": v.stats.lost,
                "segments": v.stats.segment,
            }
        finally:
            w.hard_mute()
            if v.capture:
                v.capture.join(5)
            app.processEvents()
            w.quit()
            assert not (v.capture and v.capture.is_alive())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument(
        "--warm", action="store_true", help="Preload Vosk and WeSpeaker"
    )
    parser.add_argument(
        "--display", choices=("window", "hidden", "static"), default="window"
    )
    parser.add_argument(
        "--mode", choices=("Экономичный", "Игровой"), default="Экономичный"
    )
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be positive")
    metrics = verify(
        args.models, args.seconds, warm=args.warm, display=args.display, mode=args.mode
    )
    print(json.dumps(metrics, ensure_ascii=False))
