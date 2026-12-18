"""AKI transcription evaluation on FLEURS ru_ru test (Google, CC BY 4.0).

Run on Linux from the project root with the Python package on PYTHONPATH.
    python path/to/fleurs.py path/to/models
Downloads the two pinned files into RAM. Never executes transcripts, creates
speaker profiles, saves audio, or connects to a microphone. Only aggregate
counts are printed. FLEURS: https://huggingface.co/datasets/google/fleurs
License: https://creativecommons.org/licenses/by/4.0/
"""

import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import struct
import tarfile
import time
import wave

import numpy as np
import requests
from aki.voice import Recognizer
from aki.dictation import Dictation
from aki.core import activate

REV = "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
SOURCE = f"https://huggingface.co/datasets/google/fleurs/resolve/{REV}/data/ru_ru/"


def fetch(path, size, expected, cache=None):
    if cache:
        local = cache / Path(path).name
        if local.stat().st_size != size:
            raise ValueError(path)
        with local.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(path)
        print("Verified", path, size, expected, flush=True)
        return local.open("rb")
    data = io.BytesIO()
    sha = hashlib.sha256()
    with requests.get(SOURCE + path, stream=True, timeout=(15, 120)) as stream:
        stream.raise_for_status()
        for chunk in stream.iter_content(512 * 1024):
            if data.tell() + len(chunk) > size:
                raise ValueError(path)
            sha.update(chunk)
            data.write(chunk)
    if data.tell() != size or sha.hexdigest() != expected:
        raise ValueError(path)
    data.seek(0)
    print("Verified", path, size, sha.hexdigest(), flush=True)
    return data


def tokens(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("ё", "е"))


def distance(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(previous[j] + 1, row[-1] + 1, previous[j - 1] + (x != y)))
        previous = row
    return previous[-1]


def pcm16(payload, length):
    if (
        len(payload) != 58 + length * 4
        or payload[:4] != b"RIFF"
        or payload[8:16] != b"WAVEfmt "
        or payload[50:54] != b"data"
        or struct.unpack_from("<HHIIHH", payload, 20) != (3, 1, 16000, 64000, 4, 32)
    ):
        raise ValueError("Unexpected WAV header")
    signal = np.frombuffer(payload, "<f4", offset=58)
    if not np.all(np.isfinite(signal)):
        raise ValueError("Not finite")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(np.rint(32767 * np.clip(signal, -1, 1)).astype("<i2").tobytes())
    output.seek(0)
    return output


def run(root, giga=False, cache=None, resume=False):
    assert distance("abc", "ac") == 1 and distance("кот", "код") == 1
    assert distance(tokens("Я вижу ёжика!"), tokens("Я вижу ежика")) == 0
    verified = (
        (
            "test.tsv",
            735258,
            "cd54f261220f49afbb4c128633a737eca4a22f6c0a8233d3cc891478d06676e6",
        ),
        (
            "audio/test.tar.gz",
            433142634,
            "8a0d6a0d23c3421f50c575bcf65d875cd19dadae2f7cabb415024f81b65178b1",
        ),
    )
    with fetch(*verified[0], cache) as table:
        rows = [line.split("\t") for line in table.read().decode().splitlines()]
    expected = {"test/" + r[1]: (r[3], int(r[5])) for r in rows}
    assert len(expected) == len(rows) == 775
    archive = fetch(*verified[1], cache)
    rec = Dictation(root) if giga else Recognizer(root)
    print(type(rec).__name__, flush=True)
    n = frames = exact = words = errors = empty = wake = truth = 0
    skip = 0
    if resume:
        # Only the two archived reports for this exact test split are supported.
        name = "giga-partial.txt" if giga else "vosk-partial.txt"
        lines = (Path(__file__).parent / "diagnostics" / name).read_text().splitlines()
        if lines[:2] != [
            f"Verified {path} {size} {digest}" for path, size, digest in verified
        ]:
            raise ValueError("Different corpus in checkpoint")
        fields = lines[-1].split()
        skip, target_words, errors, exact, empty, truth, wake = (
            int(fields[i]) for i in (1, 5, 7, 11, 13, 17, 19)
        )
        print("Resuming", name, lines[-1], flush=True)
    start = time.monotonic()
    with archive, tarfile.open(fileobj=archive, mode="r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            text, length = expected.pop(member.name)
            assert 0 < member.size <= 5 * 1024**2
            if n < skip:
                n += 1
                frames += length
                words += len(tokens(text))
                if n == skip and (
                    words != target_words or f"{frames / 16000:.2f}" != fields[3]
                ):
                    raise ValueError("Different checkpoint boundary")
                continue
            with tar.extractfile(member) as stream:
                buffer = pcm16(stream.read(), length)
            # The application accepts filesystem paths. Linux memfd supplies
            # an anonymous in-memory descriptor without a recording on disk.
            with os.fdopen(os.memfd_create("aki-test", os.MFD_CLOEXEC), "wb") as sample:
                sample.write(buffer.getbuffer())
                sample.flush()
                result = rec.transcribe(f"/proc/self/fd/{sample.fileno()}")
            if result == "Речь не обнаружена.":
                empty += 1
                result = ""
            reference, decoded = tokens(text), tokens(result)
            words += len(reference)
            errors += distance(reference, decoded)
            exact += reference == decoded
            truth += bool(activate(text))
            wake += bool(activate(result))
            n += 1
            frames += length
            if n % 50 == 0 or n in (1, 5, 10, 25, 775):
                print(
                    f"Clips {n} seconds {frames / 16000:.2f} words {words} edits {errors} WER {100 * errors / words:.2f}% exact {exact} empty {empty} text prefixes ref {truth} decoded {wake} elapsed {time.monotonic() - start:.2f}",
                    flush=True,
                )
    assert not expected and n == 775 and frames == 143901120
    if isinstance(rec, Recognizer):
        assert rec.spk is None and rec.extractor is None
    print("PASS complete FLEURS ru_ru test split, only file transcription")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--giga", action="store_true")
    parser.add_argument(
        "--cache", type=Path, help="Directory with test.tsv and test.tar.gz"
    )
    parser.add_argument(
        "--resume", action="store_true", help="Include archived partial counts"
    )
    run(**vars(parser.parse_args()))
