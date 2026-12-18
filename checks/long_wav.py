"""Offline acceptance using only synthetic speech and disposable files."""

from pathlib import Path
import threading
import wave

import numpy as np

from aki.transcript_ui import save_document


def verify(rec, audio, root):
    path = Path(root) / "Длинная запись.wav"
    # Repeat a command-like synthetic phrase once per 20 s, across many windows.
    pcm = np.zeros(20 * 16000, dtype="<i2")
    pcm[: len(audio)] = np.rint(32767 * np.clip(audio, -1, 1)).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        for _ in range(15):
            out.writeframes(pcm.tobytes())

    stop = threading.Event()
    try:
        rec.transcribe(path, cancel=stop, progress=lambda *_: stop.set())
    except InterruptedError:
        if not stop.is_set():
            raise
    else:
        raise RuntimeError("Cancellation ignored")

    positions = []
    text = rec.transcribe(path, progress=lambda n, total: positions.append(n))
    if (
        not positions
        or positions[-1] != 300 * 16000
        or positions != sorted(set(positions))
        or text.casefold().count("погод") < 14
    ):
        raise RuntimeError("Incomplete 5 minute WAV transcription")
    document = save_document(Path(root) / "Documents", "Проверка", text)
    if document.read_text(encoding="utf-8") != text:
        raise RuntimeError("TXT content mismatch")
