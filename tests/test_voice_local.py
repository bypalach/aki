"""Regressions for the Windows 0.1.5 voice/chat pipeline, with no personal data."""

import hashlib
from unittest.mock import Mock

import pytest
import requests

from aki.models import CAT, check_ru
from aki.storage import Store
from aki.transfers import fetch
from aki.ui import Window


@pytest.fixture
def window(qtbot, tmp_path):
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    yield w
    w.close()
    w.db.close()


@pytest.mark.parametrize("status", [416, 206])
def test_rejected_resume_restarts_full_file(tmp_path, monkeypatch, status):
    data = b"verified file"
    path = tmp_path / "vosk.zip"
    path.with_suffix(".zip.part").write_bytes(b"bad")
    bad, ok = requests.Response(), requests.Response()
    bad.status_code = status
    bad.headers["Content-Range"] = "bytes 3-12/500"
    ok.status_code = 200
    for r in (bad, ok):
        r._content_consumed = True
        r._content = data
    get = Mock(side_effect=[bad, ok])
    monkeypatch.setattr(requests, "get", get)
    fetch(
        ("https://example.invalid/model",),
        path,
        len(data),
        hashlib.sha256(data).hexdigest(),
        lambda *_: None,
    )
    assert get.call_args_list[0].kwargs["headers"]["Range"] == "bytes=3-"
    assert "Range" not in get.call_args_list[1].kwargs["headers"]
    assert path.read_bytes() == data


def test_unloadable_vosk_never_ready_and_retries_same_model(window, qtbot, monkeypatch):
    key = "Речь RU"
    window.navigate(9)
    monkeypatch.setattr("aki.ui.valid", lambda *a, **kw: True)
    model = Mock(side_effect=[RuntimeError("native error"), Mock()])
    monkeypatch.setattr("aki.voice.Recognizer.decoder", model)
    monkeypatch.setattr("aki.models.valid", lambda *a, **kw: True)
    get = Mock(side_effect=AssertionError("no implicit network"))
    monkeypatch.setattr(requests, "get", get)
    window.download(key)
    qtbot.waitUntil(lambda: not window.downloading)
    assert not window.ru_checked and window.voice_next.isHidden()
    assert "Vosk" in window.model_status.text() and window.retry_button.isVisible()
    assert window.progress.value() < 100
    window.retry_button.click()
    qtbot.waitUntil(lambda: not window.downloading)
    assert window.ru_checked and window.voice_next.isVisible()
    assert window.retry_button.isHidden() and model.call_count == 2
    assert window.progress.value() == 100
    get.assert_not_called()


def test_retry_only_failed_part_of_speech_pack(window, qtbot, monkeypatch):
    calls = []

    def transfer(root, key, progress):
        calls.append(key)
        if len(calls) == 1:
            raise ValueError("Распаковка • нет места")

    monkeypatch.setattr("aki.ui.download_model", transfer)
    window.navigate(9)
    window.pack_button.click()
    qtbot.waitUntil(lambda: not window.downloading)
    assert "Распаковка" in window.model_status.text()
    assert not window.ru_checked
    window.retry_button.click()
    qtbot.waitUntil(lambda: not window.downloading)
    assert calls[4:] == ["Речь RU"]
    assert window.retry_button.isHidden()


def test_vosk_decoder_must_accept_audio(tmp_path, monkeypatch):
    decoder = Mock()
    decoder.AcceptWaveform.side_effect = RuntimeError("native error")
    monkeypatch.setattr("aki.voice.Recognizer.decoder", lambda *_: decoder)
    with pytest.raises(ValueError, match="Vosk"):
        check_ru(tmp_path)
    decoder.AcceptWaveform.assert_called_once()


@pytest.fixture
def builtin(tmp_path, monkeypatch):
    from dataclasses import replace

    path = tmp_path / "offline/v4_ru.pt"
    path.parent.mkdir()
    data = b"test bytes"
    path.write_bytes(data)
    monkeypatch.setitem(
        CAT,
        "Silero TTS",
        replace(
            CAT["Silero TTS"], size=len(data), sha=hashlib.sha256(data).hexdigest()
        ),
    )
    monkeypatch.setattr("aki.voice.package_path", lambda _: path)
    return path


def test_clean_reply_uses_baya_without_mic_or_llm(qtbot, tmp_path, builtin):
    db = Store(tmp_path / "clean")
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.voice.speak = Mock()
    w.voice.start = Mock()
    w.engine.ai = Mock(side_effect=AssertionError("LLM not needed"))
    assert w.speak_option.isChecked() and w.voice.has_builtin(full=True)
    w.submit("Привет")
    qtbot.waitUntil(lambda: not w.busy)
    w.voice.speak.assert_called_once_with(w.reply.text())
    w.voice.start.assert_not_called()
    w.engine.ai.assert_not_called()
    w.speak_option.click()
    w.submit("Посчитай 6 * 7")
    qtbot.waitUntil(lambda: not w.busy)
    assert not db.get("speak") and w.reply.text() == "42"
    assert w.voice.speak.call_count == 1
    from aki.voice import Voice

    assert not Voice(db, None, None, None).speech_enabled()
    w.close()
    db.close()


def test_missing_russian_sapi_uses_baya(builtin, tmp_path, monkeypatch):
    import sys, threading
    from unittest.mock import MagicMock
    import numpy as np
    from aki.voice import Voice

    db = Store(tmp_path)
    db.set("speaker", "Windows")
    done = threading.Event()
    events = []

    def notice(key, value):
        events.append((key, value))
        if value == "Ожидание":
            done.set()

    v = Voice(db, notice, lambda *_: None, None)
    sd = MagicMock()
    sd.query_devices.return_value = {"default_samplerate": 48000}
    sd.OutputStream.side_effect = [OSError("stereo only"), MagicMock()]
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setitem(sys.modules, "pythoncom", MagicMock())
    sapi = MagicMock()
    sapi.client.Dispatch.return_value.GetVoices.return_value = [
        Mock(GetAttribute=lambda _: "409")
    ]
    monkeypatch.setitem(sys.modules, "win32com", sapi)
    monkeypatch.setitem(sys.modules, "win32com.client", sapi.client)
    v.synth = Mock()
    v.synth.apply_tts.return_value.numpy.return_value = np.ones(2048, dtype="f")
    v.speak("Добрый вечер")
    assert done.wait(5)
    sapi.client.Dispatch.return_value.Speak.assert_not_called()
    assert v.synth.apply_tts.call_args.kwargs["speaker"] == "baya"
    assert sd.OutputStream.call_args.kwargs["channels"] == 2
    assert not any(k == "error" for k, _ in events)
    db.close()


def test_only_exact_pinned_voice_can_enter_portable(tmp_path, builtin):
    from installer.package import archive

    name = "offline/v4_ru.pt"
    path = tmp_path / "output.zip"
    with pytest.raises(ValueError):
        archive(path, [(builtin, name)])
    archive(path, [(builtin, name)], portable=True)
    builtin.write_bytes(b"fake bytes")
    with pytest.raises(ValueError):
        archive(path, [(builtin, name)], portable=True)
