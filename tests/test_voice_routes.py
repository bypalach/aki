"""End-to-end Qt command routing. Never start programs or record from the machine."""

import hashlib
import os
import sys
from dataclasses import replace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from aki import diagnostics, llm_runtime
from aki.audio_status import Issue
from aki.models import CAT
from aki.profile import DEFAULT_THRESHOLD
from aki.storage import Store
from aki.ui import Window

MODEL = "Qwen3 1.7B"
VECTOR = np.eye(256, dtype="f")


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.set("speak", False)
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.show()
    w.engine.desktop.app = Mock(return_value="Блокнот запущен")
    w.task = Mock(return_value="Диспетчер запущен")
    monkeypatch.setattr("aki.places.launch", w.task)
    w.profile.path.write_bytes(b"synthetic-only")
    w.profile.load = lambda noisy=False: VECTOR[0]
    yield w
    w.voice.mute()
    w.hide()


def phrase(text, owner=0, frames=130, conf=1.0):
    return {
        "text": text,
        "result": [{"word": text, "conf": conf}],
        "spk": VECTOR[owner],
        "spk_frames": frames,
    }


def send(w, qtbot, text, source="keys"):
    turn = w.turn
    if source == "keys":
        w.entry.setText(text)
        qtbot.keyClick(w.entry, Qt.Key_Return)
    else:
        w.recent_voice = ("", 0)
        w.heard(
            source, None, phrase(("Аки, " if source == "continuous" else "") + text)
        )
    qtbot.waitUntil(lambda: w.turn > turn and not w.busy, timeout=4000)
    return w.reply.text()


@pytest.mark.parametrize("setting", ["disabled", "absent", "damaged"])
def test_commands_do_not_depend_on_qwen(window, qtbot, setting):
    w = window
    w.db.set("llm", "Отключена" if setting == "disabled" else MODEL)
    if setting == "damaged":
        w.engine.ai.models_root.mkdir(exist_ok=True)
        (w.engine.ai.models_root / CAT[MODEL].file).write_bytes(b"bad")
    w.engine.ai.load = Mock(side_effect=AssertionError("LLM called"))
    for via in ("keys", "once", "continuous"):
        assert ":" in send(w, qtbot, "Который час?", via)
        assert send(w, qtbot, "Открой Блокнот", via) == "Блокнот запущен"
        w.engine.desktop.app.assert_called_with("блокнот")
        assert send(w, qtbot, "Открой Диспетчер задач", via) == "Диспетчер запущен"
        w.task.assert_called_with("Taskmgr.exe")
    assert w.engine.desktop.app.call_count == w.task.call_count == 3
    w.engine.desktop.app.side_effect = ValueError("Локальный сбой")
    assert "Локальный сбой" in send(w, qtbot, "открой блокнот", "continuous")
    assert "Уточните" in send(w, qtbot, "который щас", "once")
    w.engine.ai.load.assert_not_called()
    report = diagnostics.report(w.db)
    assert all(
        "[" + k + "]" in report
        for k in ("CLOCK", "APP", "TASKMGR", "DONE", "LOCAL_FAIL", "CLARIFY")
    )
    assert "[CHAT]" not in report


def test_unknown_voice_never_becomes_chat_but_typing_still_can(window, qtbot):
    w = window
    w.engine.ai = Mock(return_value="Ответ из чата")
    assert "Уточните" in send(w, qtbot, "что это было", "continuous")
    w.engine.ai.assert_not_called()
    assert send(w, qtbot, "что это было") == "Ответ из чата"
    w.engine.ai.assert_called_once()
    assert "[CHAT]" in diagnostics.report(w.db)


def fake_input(w, monkeypatch, results):
    """Run the capture worker synchronously against synthetic VAD segments."""
    driver = MagicMock()
    driver.query_devices.return_value = {"default_samplerate": 16000}
    stream = driver.InputStream.return_value.__enter__.return_value
    stream.read.return_value = (np.full((512, 1), 0.1, dtype="f"), False)
    detector = MagicMock()
    detector.empty.return_value = False
    detector.front.samples = np.full(18000, 0.1, dtype="f")
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setitem(sys.modules, "sounddevice", driver)
    monkeypatch.setattr("aki.ui.valid", lambda *args, **kw: True)
    monkeypatch.setattr(w.voice, "speech_detector", lambda _: detector)
    w.voice.rec.decode = Mock(side_effect=results)
    return stream


@pytest.mark.parametrize("single", [True, False])
def test_talk_button_and_wake_pause(window, qtbot, monkeypatch, single):
    w = window
    samples = (
        [phrase("аки который час")]
        if single
        else [phrase("аки", frames=30), phrase("который час")]
    )
    fake_input(w, monkeypatch, samples)
    w.voice.start = lambda mode: w.voice.listen(mode)
    w.mic_button.click()
    qtbot.waitUntil(lambda: w.turn == 1 and not w.busy)
    assert ":" in w.reply.text() and w.match_bar.value() == 100
    assert w.voice.rec.decode.call_count == len(samples)
    assert ("[WAIT]" in diagnostics.report(w.db)) == (not single)
    assert w.db.get("threshold", DEFAULT_THRESHOLD) == 68


def test_continuous_wake_cannot_authorize_another_speaker_or_two_commands(
    window, monkeypatch, qtbot
):
    w = window
    inputs = [
        phrase("аки", frames=25),
        phrase("открой блокнот", owner=1),
        phrase("открой блокнот"),
    ]
    stream = fake_input(w, monkeypatch, inputs)
    stream.read.side_effect = [stream.read.return_value] * 3 + [
        OSError("device disconnected")
    ]
    w.voice.listen("continuous")
    qtbot.wait(30)
    assert not w.turn and not w.engine.desktop.app.called
    report = diagnostics.report(w.db)
    assert "[MISMATCH]" in report and "[NO_NAME]" in report
    assert w.profile.path.read_bytes() == b"synthetic-only"


def test_followup_expires_and_disabled_mic_stays_disabled(window, monkeypatch, qtbot):
    w = window
    stream = fake_input(
        w, monkeypatch, [phrase("аки", frames=21), phrase("открой блокнот")]
    )
    stream.read.side_effect = [stream.read.return_value] * 2 + [
        OSError("device disconnected")
    ]
    monkeypatch.setattr("aki.voice.FOLLOWUP_SECONDS", 0)
    w.voice.listen("continuous")
    assert "[EXPIRED]" in diagnostics.report(w.db)
    w.hard_mute()
    w.heard("once", None, phrase("открой блокнот"))
    qtbot.wait(20)
    assert (
        w.last_voice_step == "MIC_OFF"
        and not w.turn
        and not w.engine.desktop.app.called
    )


def test_voice_diagnostics_and_safe_export(window, tmp_path, monkeypatch):
    w = window
    secret = "PRIVATE-PHRASE-X"
    w.event_received("mic_issue", Issue.DENIED)
    assert "[DENIED]" in w.voice_diagnostic.text()
    w.event_received("mic", "continuous")
    w.heard("continuous", None, phrase("окей " + secret))
    assert "[NO_NAME]" in w.voice_diagnostic.text()
    w.heard("continuous", None, phrase("аки " + secret, frames=3))
    assert "[SHORT]" in w.voice_diagnostic.text()
    w.heard("continuous", None, phrase("аки " + secret, owner=1))
    assert "[MISMATCH]" in w.voice_diagnostic.text()
    w.db.add("event", secret)
    w.db.add("diagnostic", "untrusted")
    w.db.add("memory", secret)
    w.db.set("owner", secret)
    w.navigate(12)
    target = tmp_path / "отчёт.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    w.export_diagnostics()
    body = target.read_text(encoding="utf-8-sig")
    assert "[MISMATCH]" in body and "[SHORT]" in body and "[NO_NAME]" in body
    assert all(
        s not in body
        for s in (secret, str(tmp_path), "synthetic-only", "untrusted", "spk", "%")
    )
    assert not list(tmp_path.rglob("*.wav"))
    assert w.trace_list.count() > 0 and w.turn == 0
    target.write_text("existing")
    w.export_diagnostics()
    assert target.read_text() == "existing"


def test_unreadable_profile_reports_stage_without_replacing_file(window):
    w = window
    del w.profile.load
    w.voice.start = Mock()
    w.toggle_mic("continuous")
    assert "[PROFILE]" in w.voice_diagnostic.text()
    assert w.profile.path.read_bytes() == b"synthetic-only"
    w.voice.start.assert_not_called()


@pytest.mark.parametrize(
    "exception, code",
    [
        (MemoryError(), "AI_RAM"),
        (ValueError("unknown model architecture: confidential"), "AI_FORMAT"),
        (PermissionError("/private/username"), "AI_READ"),
        (ValueError("failed to create context"), "AI_CONTEXT"),
        (OSError(9, "bad file descriptor"), "AI_STDIO"),
    ],
)
def test_model_diagnostic_never_echoes_native_text(exception, code):
    err = llm_runtime.failure(exception, "load")
    assert (
        err.code == code
        and "private" not in str(err)
        and "confidential" not in str(err)
    )


def test_no_console_worker_restores_missing_descriptors():
    import subprocess

    code = """from aki.llm_runtime import ensure_output
import os,sys
sys.stdout=sys.stderr=None
os.close(1)
os.close(2)
assert ensure_output()
for fd in (1,2): os.close(os.dup(fd))
"""
    subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, timeout=20
    )


def test_chat_rejects_unsupported_header_and_reports_error(window, monkeypatch, qtbot):
    w = window
    data = b"GGUF" + (99).to_bytes(4, "little")
    monkeypatch.setitem(
        CAT,
        MODEL,
        replace(CAT[MODEL], size=len(data), sha=hashlib.sha256(data).hexdigest()),
    )
    w.db.set("llm", MODEL)
    w.engine.ai.models_root.mkdir(exist_ok=True)
    (w.engine.ai.models_root / CAT[MODEL].file).write_bytes(data)
    w.entry.setText("Расскажи про радугу")
    w.send()
    qtbot.waitUntil(lambda: not w.busy, timeout=20000)
    assert "не поддерживаются" in w.reply.text()
    assert "[AI_FORMAT]" in diagnostics.report(w.db)
    assert w.engine.ai.model is None
