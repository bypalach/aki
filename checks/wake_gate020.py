"""Replay labelled false wake candidates through offline STT and the real routing gate."""

import argparse
import json
from collections import Counter, deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from aki.assistant import create
from aki.speech.capture import FRAME, RATE
from aki.speech.endpoint import Segment
from aki.speech.recognition import alternative
from aki.storage import Store
from aki.voice import FOLLOWUP_SECONDS, Voice
from checks.soak020 import HOUR, NEGATIVE, SIZE, VOICES, Runner, fixtures, scenario

SEED = 20261222
PREFIX = FRAME * 41  # 1.312 s covers both KWS history and default cooldown.
TAIL = RATE * FOLLOWUP_SECONDS


@dataclass
class Trial:
    slot: int
    label: str
    segment: Segment
    following: Segment | None


def windows(data, labels, slots):
    """Advance through all scenes to preserve RNG, retaining at most four scenes."""
    rng = np.random.default_rng(SEED)
    queue = deque()
    previous = np.zeros(PREFIX, "f")
    for n in range(slots + 2):
        queue.append(scenario(data, n, rng) if n < slots else (None, None, None))
        if len(queue) < 3:
            continue
        kind, label, x = queue.popleft()
        if not labels or label in labels:
            yield (
                n - 2,
                label or kind,
                previous,
                x,
                [s for _, _, s in queue if s is not None],
            )
        previous = x[-PREFIX:]


def feed(endpoint, x):
    for block in x.reshape(-1, FRAME):
        endpoint.accept_waveform(block)
        if not endpoint.empty():
            segment = endpoint.front
            endpoint.pop()
            yield endpoint.ring.offset, segment


def collect(runner, labels, slots):
    """Retain only tagged segments and their potential first follow-up in RAM."""
    e = runner.endpoint
    trials = []
    counts = Counter()
    candidates = Counter()
    for n, label, previous, x, future in windows(runner.data, labels, slots):
        counts["windows"] += 1
        e.reset()
        list(feed(e, previous))
        before = runner.candidates
        segments = list(feed(e, x))
        hits = runner.candidates - before
        if not hits:
            continue
        counts["candidates"] += hits
        candidates[label] += hits
        for i, (end, segment) in enumerate(segments):
            if not segment.hit:
                continue
            if i + 1 < len(segments):
                following = segments[i + 1][1]
            else:
                budget = end + TAIL - e.ring.offset
                following = None
                for block in future:
                    if budget < FRAME:
                        break
                    next_segment = next(feed(e, block[: budget // FRAME * FRAME]), None)
                    if next_segment:
                        following = next_segment[1]
                        break
                    budget -= SIZE
            trials.append(Trial(n, label, segment, following))
            counts["tagged"] += 1
            counts["isolated"] += int(segment.only_wake)
            counts["extended"] += int(segment.confirm_only)
    return trials, dict(counts), dict(candidates)


class Gate:
    """Use Window.heard with synchronous signals and inert command destinations."""

    def __init__(self, root, db, *, okay=True):
        from aki.ui import Window

        self.db = db
        for name, value in (
            ("verify", False),
            ("okay", okay),
            ("command_giga", True),
            ("free", False),
            ("speak", False),
            ("voice_log", False),
            ("hard_mute", False),
        ):
            db.set(name, value)
        self.quitting = False
        self.recent_voice = ("", 0)
        self.voice = Voice(db, self.event, None, None)
        self.voice.root = self.voice.rec.root = self.voice.pool.root = root
        self.voice.pool.giga.root = root
        self.transcripts = SimpleNamespace(rec=self.voice.pool.giga)
        self.engine = create(db)
        self.engine.catalog.items = []
        self.profile = self.voice.profile
        self.submit = Mock()
        self.offer_command = Mock()
        self.error = Mock()
        self.bus = SimpleNamespace(
            post=SimpleNamespace(emit=lambda callback: callback()),
            event=SimpleNamespace(emit=self.event),
        )
        self.steps = []
        self.heard = Window.heard.__get__(self)

    def event(self, key, code):
        if key == "voice_step":
            self.voice_step(code)

    def voice_step(self, code):
        self.steps.append(code)

    def job(self, check, finish, *, native=False):
        finish(check())

    def decode(self, key, segment):
        # Pin a single first pass even when a model abstains. Keep the normal
        # Vosk name correction and optional GigaAM command review.
        audio = segment.samples
        speaker = segment.speaker_samples()
        if key == "vosk":
            return self.voice.vosk_read(audio, "continuous", speaker)
        return alternative(self.voice, key, audio, "continuous", speaker)

    def process(self, key, segment, *, follow=False, confirm=False):
        self.steps.clear()
        self.submit.reset_mock()
        self.offer_command.reset_mock()
        result = self.decode(key, segment)
        if segment.hit:
            result.update(acoustic_wake=True, wake_score=segment.score)
        if segment.only_wake:
            result["only_wake"] = True
        if segment.confirm_only or confirm:
            result["confirm_only"] = True
        source = "followup" if follow else "continuous"
        invited = self.heard(source, segment.samples, result) is True
        if "ASR_FAIL" in self.steps or "GIGA_FAIL" in self.steps:
            raise RuntimeError(f"Gate failed during {key}: {self.steps}")
        if self.submit.called:
            outcome = "submit"
        elif self.offer_command.called:
            outcome = "proposal"
        elif invited:
            outcome = "wait_confirm" if result.get("confirm_next") else "wait"
        elif "CLARIFY" in self.steps:
            outcome = "clarify"
        elif "UNCLEAR" in self.steps:
            outcome = "unclear"
        else:
            outcome = "discard"
        return outcome

    def replay(self, key, trials):
        counts = Counter()
        following = Counter()
        rows = {}
        for trial in trials:
            self.recent_voice = ("", 0)
            outcome = self.process(key, trial.segment)
            rows.setdefault(trial.label, Counter())[outcome] += 1
            counts[outcome] += 1
            if outcome in ("wait", "wait_confirm"):
                if trial.following is None:
                    following["timeout"] += 1
                else:
                    result = self.process(
                        key,
                        trial.following,
                        follow=True,
                        confirm=outcome == "wait_confirm",
                    )
                    following[result] += 1
        return {"key": key, "initial": counts, "by_label": rows, "followup": following}


def run(root, trials, keys=("vosk", "giga"), *, okay=True):
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        gate = Gate(root, db, okay=okay)
        try:
            for key in keys:
                print(
                    json.dumps(gate.replay(key, trials), ensure_ascii=False), flush=True
                )
        finally:
            gate.voice.pool.unload()
            gate.voice.pool.giga.unload()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--voice", choices=VOICES, default=VOICES[0])
    parser.add_argument("--labels", nargs="+", choices=NEGATIVE)
    parser.add_argument("--no-okay", action="store_true")
    args = parser.parse_args()
    runner = Runner(args.models, fixtures(args.cache), args.voice)
    trials, summary, counts = collect(runner, args.labels, 8 * HOUR)
    print(
        json.dumps({"summary": summary, "by_label": counts}, ensure_ascii=False),
        flush=True,
    )
    run(args.models, trials, okay=not args.no_okay)


if __name__ == "__main__":
    main()
