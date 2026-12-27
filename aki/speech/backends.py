"""Single-utterance, offline transcription. Nothing here can execute a command."""

from abc import ABC, abstractmethod
from pathlib import Path
from threading import Event, RLock, Thread
from time import perf_counter

import numpy as np
import psutil

from ..dictation import Dictation, check_cancelled
from ..models import GIGA, valid
from . import whisper_pack


def _ms(start):
    return round(1000 * (perf_counter() - start), 3)


def _limit(value, default, maximum):
    return value if type(value) is int and 1 <= value <= maximum else default


class SpeechToTextBackend(ABC):
    """One serialized instance per model. Inference cancellation is cooperative."""

    device = "cpu"

    def __init__(self):
        self.lock = RLock()
        self.ticket = Event()
        self.loaded = False

    @abstractmethod
    def _load(self): ...

    @abstractmethod
    def _unload(self): ...

    @abstractmethod
    def _decode(self, audio, ticket) -> str: ...

    def load(self):
        with self.lock:
            if not self.loaded:
                self._load()
                self.loaded = True

    def unload(self):
        self.cancel()
        with self.lock:
            self._unload()
            self.loaded = False

    def cancel(self):
        # Existing callers hold the old event, including callers waiting on lock.
        self.ticket.set()
        self.ticket = Event()

    def get_status(self):
        return {"loaded": self.loaded, "device": self.device}

    def get_resource_usage(self):
        p = psutil.Process()
        t = p.cpu_times()
        return {"rss_bytes": p.memory_info().rss, "cpu_seconds": t.user + t.system}

    def _run(self, audio, ticket):
        with self.lock:
            check_cancelled(ticket)
            try:
                self.load()
                check_cancelled(ticket)
                text = self._decode(audio, ticket)
                check_cancelled(ticket)
                return text.strip()
            except MemoryError:
                self.unload()
                raise

    def transcribe(self, samples) -> str:
        ticket = self.ticket
        x = np.ascontiguousarray(samples, dtype="f")
        if x.ndim != 1 or not np.isfinite(x).all():
            raise ValueError("Ожидается моносигнал 16 кГц.")
        # Reject silence, DC and sub-LSB fluctuations even in WAV replay.
        if x.size < 800 or np.std(x) < 1 / 32768:
            return ""
        return self._run(np.clip(x, -1, 1), ticket)

    def warmup(self):
        start = perf_counter()
        # GigaAM intentionally bypasses digital silence. Use a low-level test tone.
        tone = np.sin(np.arange(8000, dtype="f") * (2 * np.pi * 440 / 16000))
        self._run(tone * 0.001, self.ticket)
        return _ms(start)

    def benchmark(self, samples, repeats=3):
        """Explicit benchmark, including load time, first inference and steady state."""
        if not 1 <= repeats <= 100 or len(samples) < 800:
            raise ValueError("Проверьте число повторений и длину фразы.")
        with self.lock:
            self.unload()
            ticket = self.ticket
            start = perf_counter()
            before = self.get_resource_usage()
            peak = before["rss_bytes"]
            done = Event()

            def sample():
                nonlocal peak
                while not done.wait(0.05):
                    peak = max(peak, self.get_resource_usage()["rss_bytes"])

            monitor = Thread(target=sample, daemon=True)
            monitor.start()
            try:
                self.load()
                load_ms = _ms(start)
                check_cancelled(ticket)
                warmup_ms = self.warmup()
                durations, results = [], []
                for _ in range(repeats):
                    check_cancelled(ticket)
                    begin = perf_counter()
                    results.append(self.transcribe(samples))
                    durations.append(_ms(begin))
                check_cancelled(ticket)
            finally:
                done.set()
                monitor.join()
            after = self.get_resource_usage()
            return {
                "text": results[0],
                "stable": len(set(results)) == 1,
                "load_ms": load_ms,
                "warmup_ms": warmup_ms,
                "ms": durations,
                "rtf": sum(durations) * 16 / (len(samples) * repeats),
                "peak_rss_bytes": max(peak, after["rss_bytes"]),
                "cpu_percent": 100
                * (after["cpu_seconds"] - before["cpu_seconds"])
                / (perf_counter() - start),
                **self.get_status(),
            }


class VoskBackend(SpeechToTextBackend):
    def __init__(self, rec):
        super().__init__()
        self.rec = rec

    def _load(self):
        self.rec.decoder(False)

    def command(self, read, *args):
        # Rich Vosk results contain word alignment and may require a legacy spk model.
        with self.lock:
            try:
                return read(*args)
            finally:
                self.loaded = self.rec.model is not None

    def _unload(self):
        with self.rec.guard:
            self.rec.model = None

    def _decode(self, audio, ticket):
        return self.rec.decode(audio, check_name=False, identify=False).get("text", "")


class _PooledDictation(Dictation):
    """Share the pool lock even for raw audio and native-rate WAV windows."""

    def __init__(self, pool):
        super().__init__(pool.root)
        self.pool = pool
        self.lock = pool.lock

    def text(self, samples, rate=16000, cancel=None):
        with self.lock:
            check_cancelled(cancel)
            backend = self.pool._activate("giga")
            try:
                return super().text(samples, rate, cancel)
            except MemoryError:
                self.unload()
                raise
            finally:
                # Dictation loads lazily, including for direct WAV calls.
                backend.loaded = self.model is not None

    def unload(self):
        with self.lock:
            super().unload()
            self.pool.backends["giga"].loaded = False
            if self.pool.active == "giga":
                self.pool.active = None


class GigaAMBackend(SpeechToTextBackend):
    def __init__(self, rec):
        super().__init__()
        self.rec = rec
        self.lock = rec.lock

    def _load(self):
        with self.rec.lock:
            self.rec._load()

    def _unload(self):
        self.rec.unload()

    def _decode(self, audio, ticket):
        return self.rec.text(audio, cancel=ticket)


class WhisperBackend(SpeechToTextBackend):
    def __init__(self, root, key, db):
        super().__init__()
        self.root, self.key, self.db = root, key, db
        self.model = None
        self.gpu_failed = False
        self.limited = False
        self.config = None

    def configure(self, limited):
        config = (limited, self.db.get("stt_device"), self.db.get("stt_threads"))
        if self.config != config and self.loaded:
            self.unload()
        self.limited, self.config = limited, config

    def _open(self, device):
        import ctranslate2
        from faster_whisper import WhisperModel

        supported = ctranslate2.get_supported_compute_types(device)
        preferred = "float16" if device == "cuda" else "int8"
        self.model = WhisperModel(
            str(self.root / ("faster-whisper-" + self.key)),
            device=device,
            compute_type=preferred if preferred in supported else "float32",
            cpu_threads=1 if self.limited else _limit(self.db.get("stt_threads"), 2, 8),
            num_workers=1,
            local_files_only=True,
        )
        self.device = device

    def _load(self):
        if not whisper_pack.valid(self.root, self.key, full=True):
            raise ValueError("Проверьте файлы модели Whisper и их SHA-256.")
        if (
            not self.limited
            and self.db.get("stt_device") in ("cuda", "auto")
            and not self.gpu_failed
        ):
            try:
                import ctranslate2

                if ctranslate2.get_cuda_device_count():
                    self._open("cuda")
                    return
            except (RuntimeError, OSError, ValueError, MemoryError):
                self.gpu_failed = True
        self._open("cpu")

    def _unload(self):
        self.model = None

    def _decode(self, audio, ticket):
        try:
            return self._segments(audio, ticket)
        except InterruptedError:
            raise
        except (RuntimeError, OSError, ValueError, MemoryError):
            if self.device != "cuda":
                raise
            self.gpu_failed = True
            self.model = None
            self.loaded = False
        # CUDA libraries may fail lazily inside the generator. Discard partial text.
        check_cancelled(ticket)
        self._open("cpu")
        self.loaded = True
        return self._segments(audio, ticket)

    def _segments(self, audio, ticket):
        segments, _ = self.model.transcribe(
            audio,
            language="ru",
            temperature=0.0,
            beam_size=1 if self.limited else _limit(self.db.get("stt_beam"), 1, 5),
            condition_on_previous_text=False,
            initial_prompt=None,
            hotwords=None,
            vad_filter=False,
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
            compression_ratio_threshold=2.4,
        )
        parts = []
        for segment in segments:
            check_cancelled(ticket)
            # Abstain on an unreliable segment instead of dropping a negation.
            if not (
                segment.no_speech_prob <= 0.6
                and segment.avg_logprob >= -1.0
                and segment.compression_ratio <= 2.4
            ):
                return ""
            parts.append(segment.text.strip())
        return " ".join(parts)


class Pool:
    """Serialize model switches and keep at most one heavy STT model active."""

    def __init__(self, root, vosk_recognizer, db):
        self.root = Path(root)
        self.lock = RLock()
        self.giga = _PooledDictation(self)
        self.backends = {
            "vosk": VoskBackend(vosk_recognizer),
            "giga": GigaAMBackend(self.giga),
            **{key: WhisperBackend(self.root, key, db) for key in whisper_pack.FILES},
        }
        self.ticket = Event()
        self.active = None
        self.limited = False

    def release_whisper(self):
        with self.lock:
            if self.active in whisper_pack.FILES:
                self.backends[self.active].unload()
                self.active = None

    def available(self) -> list[str]:
        keys = [
            key
            for key, name in (("vosk", "Речь RU"), ("giga", GIGA))
            if valid(self.root, name)
        ]
        return keys + [
            k for k in whisper_pack.FILES if whisper_pack.valid(self.root, k)
        ]

    def _activate(self, key):
        """Switch under self.lock, before any decoder can load its model."""
        backend = self.backends[key]
        if self.active and self.active != key and self.backends[self.active].loaded:
            self.backends[self.active].unload()
        self.active = key
        if isinstance(backend, WhisperBackend):
            backend.configure(self.limited)
        return backend

    def _call(self, key, method, *args):
        ticket = self.ticket
        with self.lock:
            check_cancelled(ticket)
            backend = self._activate(key)
            check_cancelled(ticket)
            result = getattr(backend, method)(*args)
            check_cancelled(ticket)
            return result

    def command(self, read, *args):
        return self._call("vosk", "command", read, *args)

    def transcribe(self, key, x) -> str:
        return self._call(key, "transcribe", x)

    def dictate(self, samples, *, cancel, blocking=True):
        """Verbatim microphone audio. Optional command review must never queue."""
        ticket = self.ticket
        if not self.lock.acquire(blocking=blocking):
            return None
        try:
            check_cancelled(ticket)
            text = self.giga.text(samples, cancel=cancel)
            check_cancelled(ticket)
            return text
        finally:
            self.lock.release()

    def warmup(self, key):
        return self._call(key, "warmup")

    def benchmark(self, key, x, repeats=3):
        return self._call(key, "benchmark", x, repeats)

    def cancel(self):
        self.ticket.set()
        for backend in self.backends.values():
            backend.cancel()
        self.ticket = Event()

    def unload(self):
        self.cancel()
        with self.lock:
            for backend in self.backends.values():
                if backend.loaded:
                    backend.unload()
            self.active = None

    def compare(self, x):
        ticket, results = self.ticket, {}
        for key in self.available():
            check_cancelled(ticket)
            start = perf_counter()
            text = error = ""
            try:
                text = self.transcribe(key, x)
            except InterruptedError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate arbitrary backend failures
                # Never propagate private paths or native errors into diagnostics.
                error = type(exc).__name__
            results[key] = {"text": text, "ms": _ms(start), "error": error}
        check_cancelled(ticket)
        return results
