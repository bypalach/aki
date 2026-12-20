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
