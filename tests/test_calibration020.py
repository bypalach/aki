from contextlib import closing, contextmanager
from threading import Event, RLock
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki.speech import calibration as cal
from aki.speech import lab

PROMPTS = cal.TRAIN + cal.HOLDOUT


def recording(index=1):
    x = np.zeros(16000, "f")
    x[100:4000] = np.sin(np.arange(3900) * 0.12) * 0.08
    x[0] = index / 100
    return x


class Pool:
    def __init__(self):
        self.root = None
        self.count = 0
        self.loaded = None
        self.seen = {}

    def available(self):
        return ["giga", "vosk", "broken"]

    def warmup(self, key):
        assert self.loaded is None
        self.loaded = key
        if key == "broken":
            raise RuntimeError("private path")

    def transcribe(self, key, x):
        assert key == self.loaded
        n = round(float(x[0]) * 100)
        self.seen.setdefault(key, []).append(id(x))
        if key == "giga" and n >= len(cal.TRAIN):
            raise ValueError("private path")
        return PROMPTS[n] if key == "giga" or n != 4 else ""

    def unload(self):
        self.loaded = None
        self.count += 1


def test_holdout_failure_never_tunes_and_preserves_other_models():
    pool = Pool()
    clips = [recording(i) for i in range(len(PROMPTS))]
    best, scores = cal.compare_set(pool, clips, Event())
    assert best == "giga"
    assert cal.rank(scores) == ["giga", "vosk"]
    assert scores["broken"] == "RuntimeError"
    assert scores["giga"][1] == {"error": "ValueError"}
    assert scores["vosk"][1]["wer"] == 0
    assert scores["vosk"][0]["wer"] > 0
    assert scores["giga"][0]["rtf"] >= 0
    assert pool.seen["giga"][:15] == pool.seen["vosk"][:15] == list(map(id, clips[:15]))
    assert pool.count == 3 and pool.loaded is None
    cancel = Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        cal.compare_set(pool, clips, cancel)
    with pytest.raises(ValueError):
        cal.compare_set(pool, clips[:-1], Event())


def test_vad_hum_and_holdout_independence(monkeypatch):
    clips = [recording(i) for i in range(len(PROMPTS))]
    names = [recording() for _ in range(10)]
    noise = (0.003 * np.sin(np.arange(16000) * 2 * np.pi * 25 / 16000)).astype("f")
    heldout_gap = 20000

    def measure(root, data, minimum, cancel):
        if len(data) == len(cal.HOLDOUT):
            return [[(0, 500), (500 + heldout_gap, 600 + heldout_gap)]] * len(data)
        assert len(data) == 26
        return [[], [(0, 3000)] if minimum <= 100 else []] + [
            [(0, 1000), (13000, 14000)]
        ] * 24

    monkeypatch.setattr(cal, "_measure_vad", measure)
    _, processed, plan, lines = cal._front_end(None, {}, noise, names, clips, Event())
    assert plan == {"min_voice_ms": 100, "command_pause_ms": 950, "highpass": True}
    assert not np.array_equal(processed[0], clips[0])
    assert "4/4" in lines[-1]
    heldout_gap = 400
    assert cal._front_end(None, {}, noise, names, clips, Event())[2] == plan


def test_name_threshold_conservative_with_negatives(monkeypatch):
    monkeypatch.setattr(cal.wake, "_prepare", lambda _: (None, None, 0.72))

    def configure(self, db, lengths, vectors, threshold):
        self.threshold = threshold

    monkeypatch.setattr(cal.wake.Detector, "_configure", configure)
    monkeypatch.setattr(lab, "wake_score", lambda detector, x: x)
    values = [0.71 if "аки" in t.lower().split() else 0.5 for t in cal.TRAIN]
    assert cal._wake_tune([], values + [1, 1, 1, 1], Event())[0] == 60
    values[1] = 0.72
    sensitive, detail = cal._wake_tune([], values + [1, 0, 0, 0], Event())
    assert sensitive < 50 and "1/1" in detail and "0/3" in detail
    assert cal._wake_tune([], values + [0, 1, 1, 1], Event())[0] == sensitive


def test_recommendation_uses_measured_backup(monkeypatch):
    def missing(*_):
        raise ValueError("missing")

    monkeypatch.setattr(cal, "_measure_vad", missing)
    monkeypatch.setattr(cal, "_wake_tune", lambda *a: (50, "measured"))
    db = {}
    plan, _scores, lines, names = cal.recommend(
        Pool(),
        db,
        recording(),
        [recording()] * 10,
        [recording(i) for i in range(19)],
        Event(),
    )
    assert db == {} and len(names) == 10
    assert plan == {
        "stt_primary": "auto",
        "stt_calibrated": "giga",
        "stt_backup": "vosk",
        "wake_sensitivity": 50,
    }
    assert "Silero" in lines[0]


def test_thread_trial_restores_original_even_on_cancel(monkeypatch):
    original = {"stt_threads": 2}
    pool = Pool()
    pool.lock = RLock()
    pool.backends = {"small": SimpleNamespace(db=original, device="cpu")}
    monkeypatch.setattr("psutil.cpu_count", lambda **kwargs: 4)

    def evaluate(*args):
        assert pool.backends["small"].db["stt_threads"] == 4
        return {"p50": 70, "cer": 0.1, "wer": 0.1}

    monkeypatch.setattr(cal, "_evaluate", evaluate)
    scores = {"small": ({"p50": 100, "cer": 0.1, "wer": 0.1}, {})}
    plan = {}
    cal._cpu_trial(pool, "small", [], Event(), scores, plan, [], None)
    assert plan == {"stt_threads": 4}
    assert pool.backends["small"].db is original
    stop = Event()
    stop.set()
    with pytest.raises(InterruptedError):
        cal._cpu_trial(pool, "small", [], stop, scores, plan, [], None)
    assert pool.backends["small"].db is original
    assert pool.loaded is None


def test_record_waits_for_device_and_rejects_gaps(monkeypatch):
    import sys

    from aki import voice

    monkeypatch.setitem(sys.modules, "sounddevice", Mock())

    events = []

    @contextmanager
    def stream(*args):
        events.append("open")
        yield "stream"
        events.append("closed")

    def read(*args):
        assert "started" in events
        return np.zeros(512, "f"), False

    monkeypatch.setattr(voice, "selected_device", lambda *_: (None, 16000))
    monkeypatch.setattr(voice, "input_stream", stream)
    monkeypatch.setattr(voice, "read_input", read)
    v = SimpleNamespace(
        db={}, playing=Event(), capture=None, stats=SimpleNamespace(lost=0)
    )
    clip, rate = cal.record_clip(v, 1, Event(), lambda r: events.append("started"))
    assert events == ["open", "started", "closed"] and len(clip) == rate == 16000
    monkeypatch.setattr(voice, "read_input", lambda *_: (None, True))
    with pytest.raises(ValueError, match="пропуск"):
        cal.record_clip(v, 1, Event())
    assert v.stats.lost == 1


def test_wav_comparison_never_dispatches(monkeypatch):
    pool = Mock()
    pool.available.return_value = ["giga"]
    pool.transcribe.return_value = "Акиоткройдискорд"
    voice = SimpleNamespace(root=None, db={}, pool=pool)
    monkeypatch.setattr("aki.voice.vad", Mock(side_effect=ValueError()))
    engine = Mock()
    engine.match.return_value = (SimpleNamespace(name="app"), None)
    assert "пропущено" in lab.compare(
        voice, engine, np.zeros(32000, "f"), 16000, Event()
    )
    pool.transcribe.assert_not_called()
    result = lab.compare(voice, engine, recording(), 16000, Event())
    assert "Акиоткройдискорд → открой дискорд · app" in result
    assert all(s in result for s in ("Silero", "RAM", "CPU", "VRAM", "RTF"))
    engine.match.assert_called_once_with("открой дискорд")
    engine.execute.assert_not_called()


def test_preview_needs_consent(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget

    from aki.speech.lab_ui import LabDialog, QMessageBox
    from aki.storage import Store

    with closing(Store(tmp_path)) as db:
        w = QWidget()
        w.db = db
        w.voice = SimpleNamespace(
            pool=Pool(),
            stats=SimpleNamespace(
                rate=16000,
                queued=0,
                lost=0,
                segment=0,
                start=0,
                end=0,
                wake_score=0,
                latency_ms=0,
            ),
        )
        qtbot.addWidget(w)
        dialog = LabDialog(w)
        qtbot.addWidget(dialog)
        plan = {"stt_calibrated": "giga", "stt_backup": "vosk", "command_pause_ms": 850}
        dialog.ranking((plan, {}, [], []))
        assert "850" in dialog.preview()
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
        dialog.adopt()
        assert db.get("stt_calibrated") is None
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
        dialog.adopt()
        assert db.get("stt_calibrated") == "giga" and db.get("command_pause_ms") == 850
