"""Linux-only optional DSP check, using synthetic PCM and file-backed ALSA devices.

Run in its own process with PortAudio / ALSA installed. Never uses the default
input or output. A private ALSA config and dedicated PCM names are mandatory.
"""

from argparse import ArgumentParser
from contextlib import closing
import os
from pathlib import Path
import sys
import tempfile
import threading
import time


def check(root, models):
    if not sys.platform.startswith("linux") or "sounddevice" in sys.modules:
        raise RuntimeError("Start a new process under Linux to isolate ALSA devices.")
    directory = Path(root)
    source = directory / "input.raw"
    sink = directory / "output.raw"
    source.write_bytes(bytes(100000))
    config = directory / "alsa.conf"
    config.write_text(
        "pcm.null { type null }\n"
        f'pcm.aki_sink {{ type file slave.pcm "null" file "{sink}" format "raw" }}\n'
        'pcm.aki_source { type file slave.pcm "null" file "/dev/null" '
        f'infile "{source}" format "raw" }}\n'
        "pcm.!default { type null }\n",
        encoding="ascii",
    )
    os.environ["ALSA_CONFIG_PATH"] = str(config)
    import numpy as np
    import sounddevice as sd
    from aki.storage import Store
    from aki.voice import Voice

    def find(name):
        found = [
            (i, d)
            for i, d in enumerate(sd.query_devices())
            if d["name"] == name and sd.query_hostapis(d["hostapi"])["name"] == "ALSA"
        ]
        if len(found) != 1:
            raise ValueError(f"Missing private ALSA device: {name}")
        return found[0]

    events, text, peaks = [], [], []
    spoken = threading.Event()

    def notify(kind, status):
        events.append((kind, status))
        if kind == "speech" and status == "Ожидание":
            spoken.set()

    with closing(Store(directory / "db")) as db:
        rate = None
        for field, pcm in [("input", "aki_source"), ("output", "aki_sink")]:
            index, device = find(pcm)
            if rate and rate != int(device["default_samplerate"]):
                raise ValueError("Virtual devices disagree on the sample rate.")
            rate = int(device["default_samplerate"])
            db.set(field, index)
            db.set(field + "_name", pcm)
        db.set("speaker", "aidar")
        voice = Voice(
            db,
            notify,
            lambda frame: peaks.append(max(frame)),
            lambda mode, audio, result: text.append(result.get("text", "")),
        )
        voice.root = voice.rec.root = models
        voice.speak("Аки, открой пожалуйста браузер и покажи погоду.")
        if not spoken.wait(50) or any(k == "error" for k, v in events):
            raise RuntimeError(f"Synthesis failed: {events}")
        audio = np.fromfile(sink, dtype="float32")
        if not rate < len(audio) < rate * 10 or not 0.01 < np.max(np.abs(audio)) < 1:
            raise ValueError("Virtual output expected non-silent float32 PCM.")
        source.write_bytes(bytes(rate) + audio.tobytes() + bytes(12 * rate))
        # Keep the playback echo guard enabled. Wait for its prescribed tail.
        time.sleep(0.5)
        split = len(peaks)
        voice.start("once")
        voice.capture.join(35)
        if voice.capture.is_alive():
            voice.mute()
            raise RuntimeError("Capture timeout.")
        if any(k == "error" for k, v in events) or ("mic", "off") not in events:
            raise RuntimeError(f"Capture failed: {events}")
        if len(text) != 1 or "браузер" not in text[0] or "погоду" not in text[0]:
            raise RuntimeError(f"Recognition mismatch: {text}")
        if not max(peaks[:split], default=0) or not max(peaks[split:], default=0):
            raise RuntimeError("Missing playback or capture spectrum.")
        print("Recognized:", text[0])
        print("PASS virtual PortAudio playback and capture, Hz", rate)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="aki-audio-", dir="/tmp") as path:
        check(path, args.models)
