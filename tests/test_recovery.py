"""Reconnect, fallbacks and offline setup. No calls to live model servers."""

import hashlib
from unittest.mock import Mock

import pytest
import requests
from aki.models import CAT, SPEECH_PACK, Model, install
from aki.sources import urls_for
from aki.transfers import download, TransferError


def response(data, start=0):
    r = requests.Response()
    r.status_code = 206 if start else 200
    r._content = data[start:]
    r._content_consumed = True
    r.headers["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
    return r


def test_source_timeout_and_resume(tmp_path, monkeypatch):
    data = b"partial:remaining"
    key = "Диктор"
    model = Model(
        "test.onnx", len(data), hashlib.sha256(data).hexdigest(), CAT[key].url
    )
    monkeypatch.setitem(CAT, key, model)
    (tmp_path / "test.onnx.part").write_bytes(data[:8])
    get = Mock(
        side_effect=[requests.ConnectTimeout("sensitive-query"), response(data, 8)]
    )
    monkeypatch.setattr(requests, "get", get)
    assert install(tmp_path, key).read_bytes() == data
    assert tuple(call.args[0] for call in get.call_args_list) == urls_for(key, model)
    assert get.call_args.kwargs["headers"]["Range"] == "bytes=8-"


def test_wrong_range_never_appends(tmp_path, monkeypatch):
    r = response(b"12345", 2)
    r.headers["Content-Range"] = "bytes 2-4/105"
    monkeypatch.setattr(requests, "get", lambda *a, **kw: r)
    p = tmp_path / "a.part"
    p.write_bytes(b"12")
    with pytest.raises(TransferError):
        download("https://example.invalid", tmp_path / "a", 5, "x")
    assert p.read_bytes() == b"12"


def test_dead_sources_no_traceback_or_token(tmp_path, monkeypatch):
    get = Mock(side_effect=requests.ConnectTimeout("SENSITIVE-QUERY"))
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(TransferError) as error:
        install(tmp_path, "Речь RU")
    assert get.call_count == 3 and "SENSITIVE" not in str(error.value)


def test_failed_speech_component_does_not_block_other_three(
    tmp_path, qtbot, monkeypatch
):
    from aki.ui import Window
    from aki.storage import Store

    seen = []

    def transfer(root, key, progress):
        seen.append(key)
        if key == "Речь RU":
            raise TransferError("Нет соединения.")
        progress(1, 1)

    monkeypatch.setattr("aki.ui.download_model", transfer)
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.pack_button.click()
    qtbot.waitUntil(lambda: not w.downloading)
    assert tuple(seen) == SPEECH_PACK
    assert "Не установлено · Речь RU" in w.model_status.text()
    assert "Silero TTS" in w.model_status.text()
    assert w.pack_button.isEnabled()


def test_active_physical_network_first(monkeypatch):
    from aki.mobile import addresses
    from types import SimpleNamespace as Info
    import socket

    def nic(ip):
        return [Info(address=ip, family=socket.AF_INET)]

    monkeypatch.setattr("psutil.net_if_stats", lambda: {"Down": Info(isup=False)})
    monkeypatch.setattr(
        "psutil.net_if_addrs",
        lambda: {
            "vEthernet": nic("172.24.0.1"),
            "Down": nic("10.1.1.2"),
            "Wi-Fi": nic("192.168.2.4"),
            "Loopback": nic("127.0.0.1"),
            "Public": nic("8.8.8.8"),
        },
    )
    assert addresses() == ["192.168.2.4", "172.24.0.1"]


def test_lan_rule_scoped_without_executing_it(tmp_path):
    from aki.lan import rule_args

    program = tmp_path / "windows folder" / "AKI.exe"
    args = rule_args(program, "192.168.1.8")
    assert {
        "dir=in",
        "localip=192.168.1.8",
        "remoteip=LocalSubnet",
        "profile=private",
        "localport=8743",
        "edge=no",
        "protocol=TCP",
        f"program={program}",
    } <= set(args)
    for wrong in ("0.0.0.0", "127.0.0.1", "8.8.8.8", "10.1.2.4 & test"):
        with pytest.raises(ValueError):
            rule_args(program, wrong)
    with pytest.raises(ValueError):
        rule_args(tmp_path / "python.exe", "10.0.0.1")


def test_keyboard_without_speech_cannot_lose_hello(qtbot, tmp_path):
    from aki.ui import Window
    from aki.storage import Store
    from PySide6.QtCore import Qt

    db = Store(tmp_path)
    db.set("speak", True)
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.show()
    w.voice.speak = Mock()
    w.voice.start = Mock()
    w.engine.ai = Mock(side_effect=AssertionError("no model needed"))
    w.entry.setText("Привет!")
    qtbot.keyClick(w.entry, Qt.Key_Return)
    qtbot.waitUntil(lambda: not w.busy)
    assert "Палач" in w.reply.text() and w.reply.text() in w.dialog.toPlainText()
    assert (
        not w.voice.speak.called and not w.voice.start.called and not w.engine.ai.called
    )
    w.event_received("error", "Синтез • ошибка устройства")
    assert "Палач" in w.reply.text() and "Синтез" in w.notice.text()


def test_stop_detaches_and_late_completion_cannot_replace_answer(qtbot, tmp_path):
    import threading
    from aki.ui import Window
    from aki.storage import Store
    from PySide6.QtWidgets import QPushButton

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    gate, started, finished = threading.Event(), threading.Event(), threading.Event()

    def stuck(text):
        started.set()
        gate.wait(5)
        finished.set()
        return "Старый ответ"

    w.engine.ai = stuck
    w.submit("Большой запрос")
    qtbot.waitUntil(started.is_set, timeout=1800)
    try:
        next(
            b for b in w.controls.findChildren(QPushButton) if b.text() == "Стоп"
        ).click()
        assert not w.busy and w.reply.text() == "Отменено."
        w.submit("Привет")
        qtbot.waitUntil(lambda: not w.busy, timeout=1800)
        assert "Палач" in w.reply.text()
        w.submit("поставь таймер на минуту")
        qtbot.waitUntil(lambda: not w.busy, timeout=1800)
        assert not w.db.rows("alarm")
        w.submit("Посчитай 17+4")
        qtbot.waitUntil(lambda: not w.busy, timeout=1800)
    finally:
        gate.set()
    qtbot.waitUntil(finished.is_set, timeout=1500)
    qtbot.wait(80)
    assert w.reply.text() == "21" and not w.busy
    assert "Старый ответ" not in w.dialog.toPlainText() and not w.db.rows("alarm")


def test_real_meter_path_stereo_only_without_models(tmp_path, monkeypatch):
    import sys, numpy as np
    from unittest.mock import MagicMock
    from aki.voice import Voice
    from aki.storage import Store

    sd = MagicMock()
    sd.query_devices.return_value = {"default_samplerate": 48000}
    stream = MagicMock()
    chunk = np.zeros((1536, 2), dtype="f")
    chunk[:, 1] = np.sin(np.arange(len(chunk)) * 0.07) * 0.12
    stream.__enter__.return_value.read.return_value = chunk, False
    sd.InputStream.side_effect = [OSError("mono unavailable"), stream]
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr(
        "aki.voice.vad", lambda _: pytest.fail("voice models not needed")
    )
    events = []
    v = Voice(Store(tmp_path), lambda *args: events.append(args), lambda x: None, None)
    v.listen("level")
    assert [c.kwargs["channels"] for c in sd.InputStream.call_args_list] == [1, 2]
    assert any(key == "input_level" and level > 30 for key, level in events)
    assert events[-1] == ("mic", "off") and "Сигнал есть" in events[-2][1]
    assert not list(tmp_path.rglob("*.wav"))
