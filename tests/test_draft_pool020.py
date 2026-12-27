"""Dictation uses one pooled decoder, after any required identity check."""

import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki.models import GIGA
from aki.speech.backends import Pool
from aki.storage import Store
from aki.transcript_ui import Draft
from aki.ui import Window

SAMPLES = np.pad(np.sin(np.arange(16000) * 0.2).astype("f") * 0.2, (4000, 4000))
TEXT = "Эй, Аки! Ёж, USB и 17:30 — всё на месте?"


class Model:
    def __init__(self):
        self.decodes = []

    def create_stream(self):
        return SimpleNamespace(accept_waveform=Mock(), result=SimpleNamespace(text=TEXT))

    def decode_stream(self, stream):
        self.decodes.append(stream.accept_waveform.call_args.args)


def install(pool, monkeypatch):
    model = Model()

    def load():
        assert not any(
            b.loaded for key, b in pool.backends.items() if key != "giga"
        )
        pool.giga.model = model
        return model

    monkeypatch.setattr(pool.giga, "_load", load)
    return model


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.set("transcriber", GIGA)
    db.set("stt_primary", "vosk")
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setattr("aki.transcript_ui.valid", lambda *a: True)
    monkeypatch.setattr("aki.ui.valid", lambda _, key, **kw: key != "Речь RU")
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.voice.pool.available = lambda: ["giga"]
    w.voice.rec.decode = Mock(side_effect=AssertionError("Unexpected Vosk decoder"))
    w.voice.start = Mock()
    w.submit = Mock()
    w.error = Mock()
    w.inputs.clear()
    w.inputs.addItem("PCM")
    yield w
    w.voice.mute()
    w.hide()
    db.close()


@pytest.mark.parametrize("verify,owner", [(False, False), (True, True), (True, False)])
def test_giga_only_mic_checks_identity_before_single_verbatim_decode(
    window, qtbot, monkeypatch, verify, owner
):
    w = window
    v = w.voice
    model = install(v.pool, monkeypatch)
    w.db.set("verify", verify)
    a, b = np.eye(256, dtype="f")[:2]
    w.profile.path.touch()
    w.profile.load = Mock(return_value=a)

    def identify(x, result, *, enrollment, frames):
        assert v.rec.guard.locked()
        assert x is SAMPLES and not enrollment and frames >= 65
        result.update(spk=a if owner else b, spk_frames=frames)

    v.rec.identify = Mock(side_effect=identify)
    w.transcripts.mic_button.click()
    w.error.assert_not_called()
    v.start.assert_called_once_with("draft")
    assert v.primary("draft") == "giga"
    result = v.recognize(SAMPLES, "draft")
    assert not model.decodes and not result.get("text")
    v.rec.decode.assert_not_called()
    assert v.rec.identify.call_count == int(verify)
    if not verify:
        w.profile.load.assert_not_called()
    w.heard("draft", SAMPLES, result)
    w.event_received("mic", "off")
    if verify and not owner:
        qtbot.waitUntil(lambda: w.error.called)
        assert not model.decodes and not w.findChild(Draft)
    else:
        qtbot.waitUntil(lambda: w.findChild(Draft) is not None)
        d = w.findChild(Draft)
        assert d.editor.toPlainText() == TEXT and len(model.decodes) == 1
        assert v.pool.active == "giga" and v.pool.backends["giga"].loaded
        d.reject()
    w.submit.assert_not_called()
    v.pool.unload()
    assert v.pool.giga.model is None


def test_legacy_owner_still_requires_vosk_pack(window):
    w = window
    w.db.set("verify", True)
    w.profile.path.touch()
    w.profile.load = Mock(return_value=np.ones(128, dtype="f"))
    assert w.voice.primary("draft") == "vosk"
    w.transcripts.mic_button.click()
    w.voice.start.assert_not_called()
    assert "Речь RU" in w.error.call_args.args[0]


def test_direct_dictation_evicts_whisper_and_releases_on_pool_unload(
    window, monkeypatch
):
    pool = window.voice.pool
    install(pool, monkeypatch)
    whisper = pool.backends["small"]
    pool.active, whisper.model, whisper.loaded = "small", object(), True
    assert window.transcripts.rec.text(SAMPLES) == TEXT
    assert pool.active == "giga" and pool.backends["giga"].loaded
    assert whisper.model is None and not whisper.loaded
    pool.unload()
    assert pool.active is None and not pool.backends["giga"].loaded
    assert pool.giga.model is None


def test_wav_yields_between_chunks_and_survives_voice_start(tmp_path, monkeypatch):
    pool = Pool(tmp_path, None, {})
    model = install(pool, monkeypatch)
    path = tmp_path / "long.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", ""))
        f.writeframes(np.full(8000 * 40, 1234, dtype="<i2").tobytes())
    entered, resume = threading.Event(), threading.Event()

    def progress(done, total):
        if done < total:
            entered.set()
            assert resume.wait(4)

    with ThreadPoolExecutor(2) as executor:
        wav = executor.submit(pool.giga.transcribe, path, progress=progress)
        try:
            assert entered.wait(3)
            assert pool.active == "giga" and pool.backends["giga"].loaded
            pool.cancel()  # Voice.start() cancels the previous microphone generation.
            live = executor.submit(pool.transcribe, "giga", SAMPLES)
            assert live.result(timeout=2) == TEXT
        finally:
            resume.set()
        assert wav.result(timeout=2) == f"{TEXT} {TEXT}"
    assert [rate for rate, _ in model.decodes] == [8000, 16000, 8000]
    pool.unload()
    assert pool.giga.model is None
