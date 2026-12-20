"""Real disposable Python workers for native faults. No GGUF or microphone required."""

import hashlib
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from aki import llm_runtime
from aki.assistant import create
from aki.models import CAT
from aki.storage import Store

KEY = "Qwen3 1.7B"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.set("llm", KEY)
    db.set("hard_mute", True)
    model = CAT[KEY]
    data = b"model"
    monkeypatch.setitem(
        CAT, KEY, replace(model, size=len(data), sha=hashlib.sha256(data).hexdigest())
    )
    e = create(db, desktop=Mock())
    e.ai.models_root.mkdir()
    (e.ai.models_root / model.file).write_bytes(data)
    yield e
    e.ai.unload()
    db.close()


def stuck_load(pipe, path, sha, options):
    time.sleep(30)


def stalled(pipe, path, sha, options):
    pipe.send(("ready", None))
    pipe.recv()
    pipe.send(("token", "Начало"))
    time.sleep(30)


def crashed(pipe, path, sha, options):
    pipe.send(("ready", None))
    pipe.recv()
    pipe.close()


def healthy(pipe, path, sha, options):
    pipe.send(("ready", None))
    args = pipe.recv()
    assert args["stream"] and "радугу" in args["messages"][-1]["content"]
    pipe.send(("token", "Проверенный "))
    pipe.send(("token", "ответ"))
    pipe.send(("done", None))
    pipe.close()


@pytest.mark.parametrize(
    "worker,reason",
    [
        (stuck_load, "загрузке модели"),
        (stalled, "генерации ответа"),
        (crashed, "неожиданно завершился"),
    ],
)
def test_native_failure_releases_lock_and_next_query_runs(
    engine, monkeypatch, worker, reason
):
    monkeypatch.setattr(llm_runtime, "_worker", worker)
    monkeypatch.setattr(
        llm_runtime, "LOAD_TIMEOUT", 0.25 if worker is stuck_load else 15
    )
    monkeypatch.setattr(llm_runtime, "STALL_TIMEOUT", 0.15)
    result = engine.run("Объясни радугу")
    assert reason in result
    assert engine.ai.model is None and engine.chat.history == []
    assert engine.run("Посчитай 6*7") == "42"
    monkeypatch.setattr(llm_runtime, "_worker", healthy)
    monkeypatch.setattr(llm_runtime, "LOAD_TIMEOUT", 15)
    assert engine.run("Объясни радугу") == "Проверенный ответ"
    assert not engine.desktop.mock_calls


def test_memory_preflight_never_starts_worker(engine, monkeypatch):
    monkeypatch.setattr(
        llm_runtime.psutil, "virtual_memory", lambda: SimpleNamespace(available=2048)
    )
    start = Mock()
    monkeypatch.setattr("aki.intelligence.LocalModel", start)
    reply = engine.run("Объясни радугу")
    assert "ОЗУ" in reply and "Закройте" in reply
    start.assert_not_called()


def test_native_allocation_failure_is_actionable(engine, monkeypatch):
    monkeypatch.setattr("aki.intelligence.LocalModel", Mock(side_effect=MemoryError()))
    reply = engine.run("Объясни радугу")
    assert "памяти" in reply and "MemoryError" not in reply and "Закройте" in reply
    assert not engine.chat.history


def test_selected_missing_bad_size_and_corrupt_hash(engine):
    path = engine.ai.models_root / CAT[KEY].file
    path.unlink()
    assert "Нет файла Qwen3" in engine.run("Объясни радугу")
    path.write_bytes(b"no")
    assert "размер" in engine.run("Объясни радугу")
    path.write_bytes(b"other")
    assert "SHA-256" in engine.run("Объясни радугу")
    assert engine.ai.model is None


def test_mic_off_real_worker_stream_reaches_ui(qtbot, engine, monkeypatch):
    from aki.ui import Window

    monkeypatch.setattr(llm_runtime, "_worker", healthy)
    w = Window(engine.db, boot=False)
    qtbot.addWidget(w)
    w.show()
    w.voice.start = Mock()
    w.voice.speak = Mock()
    w.entry.setText("Объясни радугу")
    w.send()
    qtbot.waitUntil(lambda: not w.busy, timeout=16000)
    assert w.reply.text() == "Проверенный ответ"
    assert w.dialog.toPlainText().count("Проверенный ответ") == 1
    assert w.microphone == "off" and engine.db.get("hard_mute")
    w.voice.start.assert_not_called()
    w.voice.speak.assert_not_called()
    w.engine.ai.unload()
    w.close()


def test_empty_answer_has_recovery_hint(engine, monkeypatch):
    model = Mock()
    model.create_chat_completion.return_value = iter([])
    monkeypatch.setattr(engine.ai, "load", lambda: model)
    assert "пустой ответ" in engine.run("Объясни радугу")
    assert not engine.chat.history


def test_stop_interrupts_wait_for_next_token(engine, monkeypatch):
    monkeypatch.setattr(llm_runtime, "_worker", stalled)
    engine.partial = lambda _: engine.cancel.set()
    start = time.monotonic()
    assert engine.run("Объясни радугу") == "Отменено."
    assert time.monotonic() - start < 15
    assert engine.ai.model is None and not engine.chat.history
