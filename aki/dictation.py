"""Optional high quality transcription. This module has no command dispatcher."""

import threading
import wave
from pathlib import Path

import numpy as np

from .models import CAT, GIGA, valid


def check_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Расшифровка остановлена.")


def quiet_boundary(x, rate):
    """Prefer a quiet 120 ms interval near the end of the current chunk."""
    hop = max(1, rate // 50)
    start = len(x) - 6 * rate
    count = (len(x) - start) // hop
    energy = (x[start : start + count * hop].reshape(count, hop) ** 2).mean(axis=1)
    silence = np.convolve(energy, np.ones(6), mode="valid")
    return start + (int(silence.argmin()) + 3) * hop


class Dictation:
    """A single lazily loaded CPU recognizer shared by documents and drafts."""

    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.RLock()
        self.model = None

    def unload(self):
        with self.lock:
            self.model = None

    def _load(self):
        if self.model is None:
            if not valid(self.root, GIGA, full=True):
                raise ValueError(
                    "Установите или восстановите GigaAM v4 в разделе «Модели ИИ»."
                )
            import sherpa_onnx as so

            base = self.root / CAT[GIGA].file
            self.model = so.OfflineRecognizer.from_transducer(
                encoder=str(base / "encoder.int8.onnx"),
                decoder=str(base / "decoder.onnx"),
                joiner=str(base / "joiner.onnx"),
                tokens=str(base / "tokens.txt"),
                model_type="nemo_transducer",
                provider="cpu",
                num_threads=1,
            )
        return self.model

    def text(self, samples, rate=16000, cancel=None):
        """Decode one utterance as data. No wake-word substitutions."""
        with self.lock:
            check_cancelled(cancel)
            if not len(samples) or not np.any(samples):
                return ""
            model = self._load()
            check_cancelled(cancel)
            stream = model.create_stream()
            stream.accept_waveform(rate, np.ascontiguousarray(samples, dtype="f"))
            model.decode_stream(stream)
            check_cancelled(cancel)
            return stream.result.text.strip()

    def transcribe(self, path, *, cancel=None, progress=None):
        """Read bounded windows. Seek back to the selected pause for the next one."""
        parts = []
        with wave.open(str(path), "rb") as f:
            channels = f.getnchannels()
            rate = f.getframerate()
            if f.getsampwidth() != 2 or channels not in (1, 2):
                raise ValueError("Нужен WAV PCM16.")
            if not 8000 <= rate <= 96000:
                raise ValueError("Частота должна быть от 8 до 96 кГц.")
            total = f.getnframes()
            while f.tell() < total:
                check_cancelled(cancel)
                first = f.tell()
                count = min(total - first, 26 * rate)
                chunk = f.readframes(count)
                if len(chunk) != count * 2 * channels:
                    raise ValueError("Файл WAV обрывается. Проверьте запись.")
                x = (
                    np.frombuffer(chunk, "<i2")
                    .reshape(-1, channels)
                    .mean(axis=1, dtype=np.float32)
                    / 32768
                )
                if f.tell() < total:
                    pos = quiet_boundary(x, rate)
                    x = x[:pos]
                    f.setpos(first + pos)
                segment = self.text(x, rate, cancel)
                if segment:
                    parts.append(segment)
                if progress:
                    progress(f.tell(), total)
        check_cancelled(cancel)
        return " ".join(parts) or "Речь не обнаружена."
