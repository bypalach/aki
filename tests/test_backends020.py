import hashlib
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from aki.speech import backends, whisper_pack

SIGNAL = np.linspace(-0.4, 0.4, 16000, dtype="f")


class Rec:
    def __init__(self):
        self.guard = threading.Lock()
        self.model = None
        self.loads = 0

    def decoder(self, speaker):
        assert not speaker
        self.model = True
        self.loads += 1

    def decode(self, audio, check_name, identify):
        assert self.model and not check_name and not identify
        return {"text": "   данные "}


def test_lifecycle(tmp_path):
    rec = Rec()
    pool = backends.Pool(tmp_path, rec, {})
    assert pool.available() == []
    assert pool.transcribe("vosk", np.zeros(16000)) == ""
    assert pool.transcribe("vosk", np.ones(16000)) == ""
    assert rec.loads == 0
    with pytest.raises(ValueError):
        pool.transcribe("vosk", [np.nan])
    pool.warmup("vosk")
    assert pool.transcribe("vosk", SIGNAL) == "данные"
    assert rec.loads == 1
    assert pool.backends["vosk"].get_status()["loaded"]
    row = pool.benchmark("vosk", SIGNAL, repeats=5)
    assert row["stable"] and len(row["ms"]) == 5 and row["rtf"] >= 0
    assert row["peak_rss_bytes"] > 0
    pool.unload()
    assert not rec.model
    assert not pool.backends["vosk"].get_status()["loaded"]


def test_compare_isolates_failure(tmp_path, monkeypatch):
    pool = backends.Pool(tmp_path, Rec(), {})
    monkeypatch.setattr(pool, "available", lambda: ["giga", "vosk"])
    rows = pool.compare(SIGNAL)
    assert rows["giga"]["error"] == "ValueError"
    assert rows["vosk"]["text"] == "данные"
    assert rows["vosk"]["ms"] >= 0


def test_cancel_discards_stale_result(tmp_path, monkeypatch):
    pool = backends.Pool(tmp_path, Rec(), {})
    started, done = threading.Event(), threading.Event()

    def blocked(x, ticket):
        started.set()
        assert done.wait(3)
        return "устарело"

    with ThreadPoolExecutor(1) as executor, monkeypatch.context() as m:
        m.setattr(pool.backends["vosk"], "_decode", blocked)
        future = executor.submit(pool.transcribe, "vosk", SIGNAL)
        assert started.wait(3)
        pool.cancel()
        done.set()
        with pytest.raises(InterruptedError):
            future.result()
    assert pool.transcribe("vosk", SIGNAL) == "данные"


@pytest.mark.parametrize("key", ["small", "medium", "large-v3-turbo"])
def test_gpu_retry_and_whisper_options(tmp_path, monkeypatch, key):
    monkeypatch.setattr(whisper_pack, "valid", lambda *a, **kwargs: kwargs["full"])
    monkeypatch.setitem(
        sys.modules,
        "ctranslate2",
        SimpleNamespace(
            get_cuda_device_count=lambda: 1,
            get_supported_compute_types=lambda _: {"int8", "float16"},
        ),
    )
    opens = []

    class Model:
        def __init__(self, path, **kwargs):
            assert path == str(tmp_path / f"faster-whisper-{key}")
            assert kwargs["local_files_only"] and kwargs["cpu_threads"] == 2
            self.device = kwargs["device"]
            opens.append((self.device, kwargs["compute_type"]))

        def transcribe(self, audio, **kwargs):
            assert kwargs["language"] == "ru" and not kwargs["vad_filter"]
            assert not kwargs["condition_on_previous_text"] and kwargs["beam_size"] == 3
            return self.result(), None

        def result(self):
            if self.device == "cuda":
                raise RuntimeError("CUDA unavailable during decode")
            yield SimpleNamespace(
                text="активация",
                no_speech_prob=0.1,
                avg_logprob=-0.5,
                compression_ratio=1.2,
            )

    monkeypatch.setitem(
        sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model)
    )
    opts = {"stt_device": "auto", "stt_threads": 999, "stt_beam": 3}
    pool = backends.Pool(tmp_path, Rec(), opts)
    assert pool.transcribe(key, SIGNAL) == "активация"
    assert opens == [("cuda", "float16"), ("cpu", "int8")]
    monkeypatch.setattr(
        Model, "result", lambda self: [SimpleNamespace(no_speech_prob=0.99)]
    )
    assert pool.transcribe(key, SIGNAL) == ""
    assert len(opens) == 2


def test_giga_no_vosk(tmp_path, monkeypatch):
    pool = backends.Pool(tmp_path, None, {})
    monkeypatch.setattr(pool.giga, "_load", lambda: None)
    monkeypatch.setattr(pool.giga, "text", lambda x, cancel: "сейчас")
    assert pool.transcribe("giga", SIGNAL) == "сейчас"


def test_archive_integrity(tmp_path, monkeypatch):
    src = tmp_path / "данные.zip"
    root = tmp_path / "модели"
    data = b"abc"
    files = {"model.bin": (3, hashlib.sha256(data).hexdigest())}
    monkeypatch.setitem(whisper_pack.FILES, "small", files)
    monkeypatch.setitem(whisper_pack.SIZES, "small", 3)

    def archive(name, value):
        with zipfile.ZipFile(src, "w") as z:
            z.writestr(name, value)

    archive("../model.bin", data)
    with pytest.raises(ValueError):
        whisper_pack.install(root, "small", source=src)
    assert not (tmp_path / "model.bin").exists()
    archive("model.bin", b"xyz")
    with pytest.raises(ValueError, match="SHA-256"):
        whisper_pack.install(root, "small", source=src)
    archive("model.bin", data)
    dest = whisper_pack.install(root, "small", source=src)
    assert whisper_pack.valid(root, "small", full=True)
    (dest / "model.bin").write_bytes(b"xyz")
    assert not whisper_pack.valid(root, "small", full=True)
    whisper_pack.install(root, "small", source=src)
    assert whisper_pack.valid(root, "small", full=True)
    assert list(root.glob("*.damaged-*"))
    (dest / "extra").write_text("abc")
    assert not whisper_pack.valid(root, "small")


def test_benchmark_no_text_by_default(tmp_path, monkeypatch):
    from aki.speech.benchmark import evaluate

    pool = backends.Pool(tmp_path, Rec(), {})
    monkeypatch.setattr(pool, "available", lambda: ["giga", "vosk"])
    rows = evaluate(pool, SIGNAL, "данные")
    assert rows["giga"] == {"error": "ValueError"}
    assert rows["vosk"]["wer"] == 0.0
    assert "text" not in rows["vosk"]
    assert pool.active is None
