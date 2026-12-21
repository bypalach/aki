"""Offline latency probe. No microphone, Qwen, dispatcher or real profile.

The first measured pass uses new model objects, not an empty OS file cache.
The synthetic enrollment, synthesis and Qt startup are outside the measurements.
The GigaAM measurement is a separate benchmark, never an automatic action.
"""

import argparse
import json
import os
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter_ns, process_time_ns

import numpy as np

from aki.profile import VoiceError, broadband_noise, references, sample_vectors
from aki.storage import Store
from aki.voice import Recognizer, resample, vad
from checks.wake_pipeline import ENROLLMENT, VOICES

RATE = 16000
BLOCK = 512


def endpoint(samples):
    """First sample after the last amplitude at or above -50 dBFS (PCM ±1)."""
    active = np.flatnonzero(np.abs(samples) >= 10 ** (-50 / 20))
    if not active.size:
        raise ValueError("No synthetic speech above the measurement threshold")
    return int(active[-1]) + 1


def segment(detector, samples):
    """Return the first segment and its decision time on the source sample clock."""
    detector.reset()
    for end in range(BLOCK, len(samples) + 1, BLOCK):
        detector.accept_waveform(samples[end - BLOCK : end])
        if not detector.empty():
            audio = np.array(detector.front.samples, dtype="f")
            detector.pop()
            return audio, end
    raise ValueError("VAD did not emit a phrase within the padded input")


def timed(row, key, fn, *args, **kwargs):
    start = perf_counter_ns()
    cpu = process_time_ns()
    result = fn(*args, **kwargs)
    row[key + "_ms"] = (perf_counter_ns() - start) / 1e6
    row[key + "_cpu_ms"] = (process_time_ns() - cpu) / 1e6
    return result


def qt_delivery(window, code):
    """Time the worker-to-GUI queue and the actual diagnostic update, not paint."""
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    result = {}
    window.voice_step("ASR")

    def post():
        def update():
            arrived = perf_counter_ns()
            window.voice_step(code)
            result["qt_queue_ms"] = (arrived - start) / 1e6
            result["qt_update_ms"] = (perf_counter_ns() - arrived) / 1e6
            loop.quit()

        start = perf_counter_ns()
        window.bus.post.emit(update)

    worker = Thread(target=post)
    timer.start(5000)
    worker.start()
    loop.exec()
    timer.stop()
    worker.join()
    if not result:
        raise TimeoutError("No delivery through the AKI Qt event queue")
    return result


def measure(window, root, repeats, giga):
    voice = window.voice
    voice.root = voice.rec.root = window.transcripts.rec.root = root
    voice.builtin = root / "v4_ru.pt"

    def say(text):
        return np.pad(resample(voice.render(text), 24000), (3200, 32000))

    # Separate enrollment objects. No user files or simulated profile scores.
    def enroll():
        detector = vad(root)
        rec = Recognizer(root)
        vectors = []
        for phrase in ENROLLMENT:
            audio, _ = segment(detector, say(phrase))
            vectors.append(sample_vectors(rec.decode(audio, enrollment=True)))
        return references(vectors)

    pair = enroll()
    window.profile.load = lambda noisy=False: pair[int(noisy)]
    samples = say("Аки, который час?")
    last = endpoint(samples)
    rows = []

    def verify(audio, result):
        voice.rec.embed(audio, result)
        if "spk" in result:
            result["broadband"] = broadband_noise(audio)
        try:
            return "VERIFIED" if window.profile.authorize(result) else "NO_NAME"
        except VoiceError as exc:
            return exc.code

    for index in range(repeats + 1):
        row = {}
        if index == 0:
            detector = timed(row, "vad_init", vad, root)
        audio, decision = timed(row, "vad_feed", segment, detector, samples)
        if decision < last:
            raise ValueError("Split speech cannot measure the final VAD delay")
        row["vad_wait_ms"] = 1000 * (decision - last) / RATE
        # Use the same local ASR and embedding routines, separating WeSpeaker
        # from Vosk for this single non-enrollment, non-legacy phrase.
        result = timed(row, "vosk", voice.rec.decode, audio, identify=False)
        code = timed(row, "profile", verify, audio, result)
        if giga and not timed(row, "giga", window.transcripts.rec.text, audio):
            raise ValueError("GigaAM returned an empty transcript")
        row.update(qt_delivery(window, code))
        print("cold" if not index else f"warm-{index}", code, summary(row), flush=True)
        if index:
            rows.append(row)

    print("warm-median", summary({k: median(r[k] for r in rows) for k in rows[0]}))


def summary(row):
    return json.dumps({k: round(v, 3) for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("--speaker", choices=VOICES, default="aidar")
    parser.add_argument("--repeats", type=int, default=3, help="Number of warm runs")
    parser.add_argument("--giga", action="store_true", help="Also time GigaAM v4")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory() as temp, closing(Store(temp)) as db:
        db.set("speak", False)
        db.set("speaker", args.speaker)
        window = Window(db, boot=False)
        window.show()
        app.processEvents()
        try:
            measure(window, args.models, args.repeats, args.giga)
        finally:
            window.close()


if __name__ == "__main__":
    main()
