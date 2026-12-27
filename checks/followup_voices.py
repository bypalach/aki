"""Measure two-part wake requests through the Qt button, with a silent fake driver."""

import os
import sys
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

import numpy as np

from aki.profile import references, sample_vectors
from aki.speech.endpoint import Endpoint
from aki.storage import Store
from aki.voice import resample, vad
from checks.pcm_input import callback_driver
from checks.voice_timing import BLOCK, RATE, endpoint, segment
from checks.wake_pipeline import ENROLLMENT, VOICES


class Progress:
    """Count actual VAD segments on the pump, then await their decisions in Qt."""

    terminal = (
        "WAIT",
        "NO_NAME",
        "ASR_EMPTY",
        "ASR_TIMEOUT",
        "MISMATCH",
        "SHORT",
        "UNCLEAR",
        "CLARIFY",
        "DUPLICATE",
        "SUBMIT",
        "ACOUSTIC",
    )
    errors = (
        "ASR_FAIL",
        "INPUT_GAP",
        "PACK",
        "PROFILE",
        "MISSING",
        "UNAVAILABLE",
        "CHANGED",
        "DENIED",
        "STT_FALLBACK",
    )

    def __init__(self, total):
        self.total = total
        self.started = None
        self.processed = Event()
        self.ends = []
        self.starts = []
        self.decisions = []
        self.failure = None

    def frame(self, detector):
        # The callback may be far ahead of the pump. Count a segment as soon
        # as it is published, before SegmentPump pops it for the STT queue.
        if self.processed.is_set():
            return
        if not detector.empty():
            self.ends.append(detector.front.end)
        if (
            detector.ring.offset >= self.total
            and not detector.active
            and detector.pending is None
        ):
            self.processed.set()

    def step(self, code):
        if code in self.errors:
            self.failure = code
        elif code == "ASR":
            self.starts.append(monotonic())
        elif code in self.terminal:
            self.decisions.append((code, monotonic()))

    def done(self):
        if self.failure:
            raise RuntimeError(f"Invalid synthetic input trial: {self.failure}")
        if not self.processed.is_set():
            return False
        if max(len(self.starts), len(self.decisions)) > len(self.ends):
            raise RuntimeError("More ASR events or decisions than VAD segments")
        return len(self.starts) == len(self.ends) == len(self.decisions)

    def timings(self, prefix_end, speech_end, question_start):
        def latency(t, sample):
            return round(1000 * (t - self.started - sample / RATE))

        wait = next(
            (
                t
                for end, (code, t) in zip(self.ends, self.decisions, strict=True)
                if code == "WAIT" and end <= question_start
            ),
            None,
        )
        answered = (
            self.ends
            and self.ends[-1] > question_start
            and self.decisions[-1][0] != "WAIT"
        )
        return {
            "wait_ms": latency(wait, prefix_end)
            if wait is not None and prefix_end
            else None,
            "decision_ms": latency(self.decisions[-1][1], speech_end)
            if answered
            else None,
            "asr_to_decision_ms": [
                round(1000 * (t - start))
                for start, (_, t) in zip(self.starts, self.decisions, strict=True)
            ],
        }


def blocks(samples, progress):
    # The driver delivers a complete first packet immediately. Its final
    # sample, not the first one, belongs to this instant on the source clock.
    progress.started = monotonic() - BLOCK / RATE
    for start in range(0, len(samples), BLOCK):
        chunk = samples[start : start + BLOCK]
        if len(chunk) < BLOCK:
            chunk = np.pad(chunk, (0, BLOCK - len(chunk)))
        yield chunk[:, None], False
    # Remain connected until the UI switches the input off.
    while True:
        yield np.zeros((BLOCK, 1), dtype="f"), False


def trial(app, window, stream, question, *, intro=None):
    question_start = len(intro) if intro is not None else 0
    data = np.concatenate([intro, question]) if question_start else question
    prefix_end = endpoint(intro) if question_start else None
    speech_end = question_start + endpoint(question)
    progress = Progress(len(data))
    stream.read.side_effect = blocks(data, progress)
    window.recent_voice = ("", 0)
    window.db.remove("diagnostic")
    window.submit = Mock(side_effect=lambda *_: progress.step("SUBMIT"))
    accept = Endpoint.accept_waveform
    voice_step = window.voice_step

    def observe(detector, x):
        accept(detector, x)
        progress.frame(detector)

    def record(code):
        progress.step(code)
        voice_step(code)

    with (
        patch.object(Endpoint, "accept_waveform", observe),
        patch.object(window, "voice_step", record),
    ):
        try:
            window.background_button.click()
            deadline = monotonic() + len(data) / RATE + 30
            while True:
                app.processEvents()
                if progress.done():
                    break
                if monotonic() >= deadline:
                    raise TimeoutError(
                        f"VAD drained={progress.processed.is_set()}, "
                        f"segments={len(progress.ends)}, ASR={len(progress.starts)}, "
                        f"decisions={[code for code, _ in progress.decisions]}"
                    )
                sleep(0.005)
        finally:
            window.hard_mute()
            thread = window.voice.capture
            if thread:
                thread.join(5)
                assert not thread.is_alive()
            app.processEvents()
    timings = progress.timings(prefix_end, speech_end, question_start)
    codes = [row[1] for row in reversed(window.db.rows("diagnostic"))]
    assert "CONTINUOUS" in codes and "INPUT_END" in codes and "ASR_FAIL" not in codes
    assert window.submit.call_count <= 1
    if window.submit.called:
        command, source = window.submit.call_args.args
        gate = "VERIFIED" if window.db.get("verify", True) else "ANY"
        assert source == "voice" and gate in codes
        skill, _ = window.engine.match(command)
        return codes, skill.name if skill else "unknown", timings
    return codes, None, timings


def check(models, speakers, *, any_voice=False, long_question=False):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        db.set("speak", False)
        db.set("verify", True)
        db.set("command_giga", False)
        db.set("okay", False)
        window = Window(db, boot=False)
        window.show()
        window.submit = Mock()
        window.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen"))
        voice = window.voice
        voice.root = voice.rec.root = voice.pool.root = models
        db.set("stt_primary", "vosk")
        voice.builtin = models / "v4_ru.pt"
        detector = vad(models)

        def say(text):
            return np.pad(resample(voice.render(text), 24000), (2400, 24000))

        def enroll(text):
            x, _ = segment(detector, say(text))
            return sample_vectors(voice.rec.decode(x, enrollment=True))

        driver, stream = callback_driver()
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
                        intro = say(prefix) if prefix else None
                        codes, route, timings = trial(
                            app, window, stream, question, intro=intro
                        )
                        totals["no_question_decision"] += timings["decision_ms"] is None
                        totals["timeouts"] += codes.count("ASR_TIMEOUT")
                        print(speaker, key, route or "-", *codes, timings, flush=True)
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
