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


def fake_input(w, monkeypatch, results, *, live=False):
    """Run the capture worker synchronously against synthetic VAD segments."""
    driver = MagicMock()
    driver.query_devices.return_value = {"default_samplerate": 16000}
    stream = driver.InputStream.return_value.__enter__.return_value
    if live:
        from checks.pcm_input import callback_driver

        driver, stream = callback_driver()
    stream.read.return_value = (np.full((512, 1), 0.1, dtype="f"), False)
    detector = MagicMock()
    detector.empty.return_value = False
    detector.front.samples = np.full(18000, 0.1, dtype="f")
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setitem(sys.modules, "sounddevice", driver)
    monkeypatch.setattr("aki.ui.valid", lambda *args, **kw: True)
    if live:
        # Real callback/worker, scripted utterances instead of an installed model.
        detector.front.hit = detector.front.only_wake = False
        monkeypatch.setattr("aki.voice.vad", lambda *args, **kwargs: detector)
        monkeypatch.setattr("aki.speech.endpoint.Endpoint", lambda *args: detector)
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


@pytest.mark.parametrize(
    ("duration", "owner", "expected"),
    [(7, 0, "DONE"), (7, 1, "MISMATCH"), (18, 0, "ASR_TIMEOUT")],
)
def test_slow_command_after_wake_in_main_window(
    window, qtbot, monkeypatch, duration, owner, expected
):
    w = window
    now = 100
    clock = Mock(monotonic=lambda: now)
    monkeypatch.setattr("aki.voice.time", clock)
    monkeypatch.setattr("aki.ui.time", clock)
    w.engine.ai.load = Mock(side_effect=AssertionError("Unexpected Qwen"))

    def decode(*args, **kwargs):
        nonlocal now
        if w.voice.rec.decode.call_count == 1:
            return phrase("аки", frames=21)
        now += duration
        return phrase("который час", owner=owner)

    fake_input(w, monkeypatch, decode)
    w.voice.start = lambda mode: w.voice.listen(mode)
    w.mic_button.click()
    qtbot.waitUntil(lambda: f"[{expected}]" in diagnostics.report(w.db) and not w.busy)
    report = diagnostics.report(w.db)
    assert "[WAIT]" in report and "[EXPIRED]" not in report
    assert w.voice.rec.decode.call_count == 2
    if expected == "DONE":
        assert w.turn == 1 and ":" in w.reply.text()
        assert "[CLOCK]" in report and "[VERIFIED]" in report
    else:
        assert not w.turn and "[CLOCK]" not in report
    w.engine.ai.load.assert_not_called()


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


def test_unreadable_profile_reports_stage_without_replacing_file(window, monkeypatch):
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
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


def test_background_without_speaker_model_then_restore_owner(
    window, monkeypatch, qtbot
):
    w = window
    original = w.profile.path.read_bytes()
    assert not w.any_voice.isChecked() and not w.voice_log.isChecked()
    w.any_voice.click()
    assert w.db.get("verify") is False
    readings = [
        phrase("разговор рядом"),
        phrase("аки", frames=20),
        phrase("который час", owner=1),
    ]
    stream = fake_input(w, monkeypatch, readings, live=True)

    def consume(n):
        if w.voice.rec.decode.call_count == len(readings):
            # The queued submission must be processed before the user mutes.
            w.voice.cancel.wait(5)
            raise OSError("end of synthetic stream")
        return stream.read.return_value

    stream.read.side_effect = consume
    required = []
    monkeypatch.setattr("aki.ui.valid", lambda root, key: required.append(key) or True)
    with monkeypatch.context() as m:
        m.setattr(w.profile, "load", Mock(side_effect=AssertionError("profile read")))
        w.background_button.click()
        qtbot.waitUntil(lambda: w.turn == 1 and not w.busy)
        w.profile.load.assert_not_called()
        assert w.microphone == "continuous"
        assert "любой голос" in w.mic_status.text()
        # Cancelling an edit while listening must leave both capture and the
        # current authorization rule alone. The control is no longer inert.
        confirm = Mock(return_value=False)
        m.setattr(w, "confirm_voice_change", confirm)
        w.any_voice.click()
        confirm.assert_called_once_with(w.any_voice, False)
        assert w.microphone == "continuous" and w.any_voice.isChecked()
        assert not w.db.get("verify") and not w.voice.cancel.is_set()
        w.background_button.click()
        qtbot.waitUntil(lambda: w.microphone == "off")
    assert ":" in w.reply.text()
    assert required == ["Речь RU", "Silero VAD"]
    assert all(
        call.kwargs["identify"] is False for call in w.voice.rec.decode.call_args_list
    )
    assert "[WAIT]" in diagnostics.report(w.db)
    assert "[ANY]" in diagnostics.report(w.db)
    assert w.any_voice.isEnabled()
    w.any_voice.click()
    assert w.db.get("verify") is True
    qtbot.waitUntil(lambda: not w.voice.capture.is_alive())
    stream.read.side_effect = None
    w.voice.rec.decode = Mock(return_value=phrase("аки открой блокнот", owner=1))
    w.mic_button.click()
    qtbot.waitUntil(lambda: w.microphone == "off")
    assert w.last_voice_step == "MISMATCH" and w.turn == 1
    assert w.profile.path.read_bytes() == original


def test_no_profile_any_voice_and_mic_permissions(window, monkeypatch, qtbot):
    w = window
    w.profile.path.unlink()
    fake_input(w, monkeypatch, [phrase("который час")])
    w.voice.start = Mock()
    w.background_button.click()
    assert w.last_voice_step == "PROFILE"
    w.any_voice.click()
    w.probe_button.click()
    assert w.last_voice_step == "PROFILE"
    monkeypatch.setattr("aki.audio_status.denied", lambda: True)
    w.background_button.click()
    assert w.last_voice_step == "DENIED"
    w.voice.start.assert_not_called()
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    w.voice.start = lambda mode: w.voice.listen(mode)
    w.mic_button.click()
    qtbot.waitUntil(lambda: w.turn == 1 and not w.busy)
    assert ":" in w.reply.text() and w.microphone == "off"
    assert not w.profile.path.exists()


def test_background_startup_stop_has_priority(window, monkeypatch):
    from aki.onboarding import startup

    w = window
    fake_input(w, monkeypatch, [])
    w.db.set("onboarded", True)
    w.db.set("splash", False)
    w.voice.start = Mock(side_effect=lambda mode: w.event_received("mic", mode))
    w.any_voice.click()
    w.listen_start.click()
    startup(w)
    w.voice.start.assert_called_once_with("continuous")
    w.background_button.click()
    assert w.db.get("hard_mute") and w.voice.cancel.is_set()
    w.event_received("mic", "off")
    startup(w)
    assert w.voice.start.call_count == 1 and w.microphone == "off"
    assert "приостановлен" in w.start_hint.text()
    w.background_button.click()
    assert not w.db.get("hard_mute") and "приостановлен" not in w.start_hint.text()


def test_sleep_requires_wake_even_with_free_mode_and_any_voice(window, qtbot):
    w = window
    w.any_voice.click()
    w.free_voice.click()
    w.heard("continuous", None, phrase("аки усни"))
    qtbot.waitUntil(lambda: w.turn == 1 and not w.busy)
    assert w.engine.sleeping
    w.heard("continuous", None, phrase("проснись"))
    assert w.heard("continuous", None, phrase("аки")) is True
    w.heard("followup", None, phrase("открой блокнот"))
    qtbot.wait(20)
    assert w.engine.sleeping and w.turn == 1
    w.engine.desktop.app.assert_not_called()
    assert w.heard("continuous", None, phrase("аки")) is True
    w.heard("followup", None, phrase("проснись"))
    qtbot.waitUntil(lambda: w.turn == 2 and not w.busy)
    assert not w.engine.sleeping


def test_opt_in_voice_journal_only_records_addressed_commands(window, qtbot):
    w = window

    def rows():
        return [s for _, s, _, _ in w.db.rows("event") if s.startswith("Речь ·")]

    w.heard("once", None, phrase("который час"))
    qtbot.waitUntil(lambda: w.turn == 1 and not w.busy)
    assert rows() == []
    w.voice_log.click()
    w.heard("continuous", None, phrase("разговор рядом"))
    w.heard("continuous", None, phrase("аки открой блокнот", owner=1))
    w.heard("interrupt", None, phrase("аки замолчи"))
    assert rows() == []
    w.heard("once", None, phrase("плохо слышно", conf=0.1))
    assert len(rows()) == 1 and "плохо слышно" in rows()[0]
    w.engine.catalog.resolve = Mock(return_value="Выбран Discord")
    result = phrase("аки открой де с карты")
    result["discord_command"] = "открой дискорд"
    w.heard("continuous", None, result)
    qtbot.waitUntil(lambda: w.turn == 2 and not w.busy)
    w.engine.catalog.resolve.assert_called_once_with("дискорд")
    assert len(rows()) == 2 and "аки открой де с карты" in rows()[0]
    assert "де с карты" not in diagnostics.report(w.db)
    w.voice_log.click()
    w.heard("once", None, phrase("плохо слышно", conf=0.1))
    assert len(rows()) == 2


@pytest.mark.parametrize(
    "words,okay,conf,expected",
    [
        ("аки выключи компьютер", False, 1, "WAKE_FOUND"),
        ("окей открой дискорд", True, 1, "WAKE_ALIAS"),
        ("окей открой дискорд", False, 1, "WAKE_MISS"),
        ("пакет который час", False, 1, "WAKE_MISS"),
        ("аки", False, 0.25, "WAKE_UNCLEAR"),
        ("", False, 1, "WAKE_EMPTY"),
    ],
)
def test_wake_button_only_previews_a_single_phrase(
    window, monkeypatch, words, okay, conf, expected
):
    w = window
    w.navigate(6)
    w.profile.path.unlink()
    w.profile.load = Mock(side_effect=AssertionError("Unexpected profile read"))
    w.submit = Mock(side_effect=AssertionError("Never route a probe"))
    w.db.set("okay", okay)
    w.db.set("verify", True)
    w.db.set("free", True)
    w.db.set("voice_log", True)
    w.db.set("command_giga", True)
    w.db.set("hard_mute", True)
    fake_input(w, monkeypatch, [{"text": words, "result": [{"conf": conf}]}])
    checked = []

    def available(root, name, *args, **kwargs):
        checked.append(name)
        return name in ("Речь RU", "Silero VAD")

    monkeypatch.setattr("aki.ui.valid", available)
    w.voice.start = lambda mode: w.voice.listen(mode)
    w.wake_button.click()
    assert "Диктор" not in checked and "Диктор Vosk" not in checked
    assert w.microphone == "off" and w.wake_button.isEnabled()
    assert w.db.get("hard_mute") and w.db.get("verify")
    assert not w.profile.path.exists()
    w.profile.load.assert_not_called()
    assert w.voice.rec.decode.call_args.kwargs == {"identify": False}
    assert w.voice.rec.decode.call_count == 1
    w.submit.assert_not_called()
    assert "Команда не выполнялась" in w.probe_info.text()
    report = diagnostics.report(w.db)
    assert (
        "[WAKE_TEST]" in report and "[INPUT_OK]" in report and f"[{expected}]" in report
    )
    assert not any(k in report for k in ("[GIGA_CHECK]", "[VOICE]", "[CHAT]"))
    if words:
        assert words in w.probe_info.text()
        if " " in words:
            assert words not in report
    assert not any("Речь ·" in row[1] for row in w.db.rows("event"))
    assert not list(w.db.root.rglob("*.wav"))
    assert w.wake_preview_timer.isActive()
    w.navigate(0)
    assert "Текст проверки скрыт" in w.probe_info.text()
    assert not w.wake_preview_timer.isActive()


def test_wake_button_cannot_show_cancelled_output(window):
    w = window
    w.navigate(6)
    w.submit = Mock()
    ticket = w.voice.cancel
    w.hard_mute()
    w.event_received("wake_result", (ticket, ("INPUT_OK", "WAKE_FOUND"), "PRIVATE"))
    assert "PRIVATE" not in w.probe_info.text()
    assert "[WAKE_FOUND]" not in diagnostics.report(w.db)
    w.submit.assert_not_called()


def test_leaving_voice_page_hides_pending_wake_preview(window):
    w = window
    w.navigate(6)
    w.probe_pending = True
    w.navigate(0)
    w.event_received(
        "wake_result", (w.voice.cancel, ("INPUT_OK", "WAKE_FOUND"), "PRIVATE")
    )
    w.navigate(6)
    assert "[WAKE_FOUND]" in diagnostics.report(w.db)
    assert not w.probe_pending and not w.wake_preview_timer.isActive()
    assert "PRIVATE" not in w.probe_info.text()


@pytest.mark.parametrize("source", ["followup", "continuous"])
def test_unconfirmed_acoustic_candidate_is_private(window, source):
    from aki.voice_log import phrase_rows

    w = window
    for key in ("voice_log", "command_giga"):
        w.db.set(key, True)
    w.db.set("verify", False)
    w.job = Mock()
    result = phrase("как прошел день", conf=0.2)
    result.update(acoustic_wake=True, confirm_only=source == "followup")
    w.heard(source, np.zeros(16000), result)
    assert not phrase_rows(w.db) and not w.voice_offer
    assert w.last_voice_step == "CLARIFY"
    w.job.assert_not_called()


def test_isolated_wake_inherits_confirmation(window):
    result = phrase("аки")
    result["confirm_only"] = True
    assert window.heard("continuous", None, result) is True
    assert result["confirm_next"] and window.last_voice_step == "WAIT"


def test_dictionary_takes_precedence_over_automated_discord(window, qtbot):
    from aki.speech.corrections import save

    w = window
    save(w.db, "открой дисконт", "открой стим")
    w.db.set("command_giga", True)
    w.submit = Mock()
    w.transcripts.rec.text = Mock()
    result = phrase("аки открой дисконт")
    result["discord_command"] = "открой дискорд"
    w.heard("continuous", np.zeros(16000), result)
    qtbot.waitUntil(lambda: w.submit.called)
    w.submit.assert_called_once_with("открой дисконт", "voice")
    w.transcripts.rec.text.assert_not_called()
