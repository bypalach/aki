"""Offline diagnostic for an explicitly selected WAV. No execution or model downloads."""

import argparse
import json
from pathlib import Path

from ..voice import Recognizer
from .backends import Pool
from .lab import metrics, read_wav


def evaluate(pool, samples, reference=None, *, repeats=3, show_text=False):
    rows = {}
    for key in pool.available():
        try:
            row = pool.benchmark(key, samples, repeats)
            if reference:
                row.update(metrics([(reference, row["text"], ms) for ms in row["ms"]]))
            if not show_text:
                del row["text"]
            rows[key] = row
        except InterruptedError:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate optional native modules
            rows[key] = {"error": type(exc).__name__}
        finally:
            pool.unload()
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("wav", type=Path)
    parser.add_argument("--reference", type=Path, help="UTF-8 reference text file")
    parser.add_argument("--show-text", action="store_true")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--device", choices=["cpu", "cuda", "auto"], default="cpu")
    parser.add_argument("--threads", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--beam", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 100:
        parser.error("Expected 1 to 100 repetitions")
    samples, rate = read_wav(args.wav)
    ref = (
        args.reference.read_text(encoding="utf-8-sig").strip()
        if args.reference
        else None
    )
    settings = {
        "stt_device": args.device,
        "stt_threads": args.threads,
        "stt_beam": args.beam,
    }
    pool = Pool(args.models, Recognizer(args.models), settings)
    rows = evaluate(pool, samples, ref, repeats=args.repeats, show_text=args.show_text)
    report = {"sample_rate": rate, "seconds": len(samples) / 16000, "models": rows}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not rows or any("error" in row for row in rows.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
