"""Compare Vosk and the wake front ends on one cached, synthetic PCM corpus.

The worker imports AKI from the requested local checkout and has no dispatcher.
Only use trusted checkouts. No downloads, access to the microphone or TTS.
"""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np


def worker(models, archive, phrases):
    from aki import __version__
    from aki.core import WAKE
    from aki.storage import Store
    from aki.voice import Voice, vad

    rows = []
    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        np.load(archive, allow_pickle=False) as data,
    ):
        db.set("verify", False)
        db.set("okay", False)
        db.set("stt_primary", "vosk")
        voice = Voice(db, lambda *_: None, None, None)
        voice.root = voice.rec.root = models
        modern = hasattr(voice, "pool")
        if modern:
            from aki.speech.capture import Stats
            from aki.speech.endpoint import Endpoint
            from aki.speech.wake import _prepare

            voice.pool.root = models
        voice.rec.decoder(False)
        for speaker in ("ru+m3", "ru+f3"):
            if modern:
                detector = Endpoint(
                    vad(models, 330, minimum=160),
                    {},
                    Stats(),
                    lambda *_: None,
                    "continuous",
                )
                examples = [data[str((speaker, n, "Аки"))] for n in range(130, 230, 10)]
                detector.wake._configure({}, *_prepare(examples))
            else:
                detector = vad(models)
            for phrase in phrases:
                audio = data[str((speaker, 175, phrase))]
                stream = np.pad(audio, (6400, 32000))
                detector.reset()
                found = acoustic = False
                spans = []
                for i in range(0, len(stream) - 511, 512):
                    detector.accept_waveform(stream[i : i + 512])
                    if not detector.empty():
                        front = detector.front
                        acoustic |= bool(getattr(front, "hit", False))
                        spans.append(np.asarray(front.samples, dtype="f").copy())
                        detector.pop()
                elapsed = 0.0
                text = []
                for x in spans:
                    start = perf_counter()
                    result = voice.recognize(x, "continuous")
                    elapsed += (perf_counter() - start) * 1000
                    text.append(result.get("text", ""))
                    found |= bool(WAKE.match(voice.profile.wake_text(result)))
                rows.append(
                    [phrase, " ".join(text), bool(spans), found, acoustic, elapsed]
                )
    print(json.dumps([__version__, rows], ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--worker", action="store_true")
    args = parser.parse_args()
    if args.worker:
        worker(args.models, args.archive, json.load(sys.stdin))
        return
    from aki.speech.lab import metrics
    from checks.wake020 import NEGATIVE, POSITIVE

    for root in args.roots:
        if not (root / "aki" / "voice.py").is_file():
            parser.error(f"Not an AKI source tree: {root}")
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                str(args.models.resolve()),
                str(args.archive.resolve()),
                ".",
                "--worker",
            ],
            cwd=root,
            env={**os.environ, "PYTHONPATH": str(root.resolve()), "PYTHONUTF8": "1"},
            input=json.dumps(POSITIVE + NEGATIVE),
            text=True,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            check=True,
        )
        version, rows = json.loads(result.stdout)
        summary = {"version": version}
        for name, phrases in (("positive", POSITIVE), ("negative", NEGATIVE)):
            group = [row for row in rows if row[0] in phrases]
            summary[name] = {
                "clips": len(group),
                "segmented": sum(row[2] for row in group),
                "text_wake": sum(row[3] for row in group),
                "acoustic": sum(row[4] for row in group),
                "either": sum(row[3] or row[4] for row in group),
            }
        quality = metrics([(r[0], r[1], r[5]) for r in rows])
        summary.update(wer=quality["wer"], cer=quality["cer"])
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
