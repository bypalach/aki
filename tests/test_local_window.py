"""End-to-end Qt routing with an isolated database and a simulated OS launch boundary."""

import os
import re
from pathlib import Path
from unittest.mock import Mock, call

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt

from aki import intelligence, places, windows
from aki.models import CAT
from aki.storage import Store
from aki.ui import Window

KEY = "Qwen3 1.7B"


@pytest.fixture
def window(tmp_path, qtbot, monkeypatch):
    db = Store(tmp_path)
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.show()
    monkeypatch.setattr(w.voice, "speech_enabled", lambda: False)

    # Use both real adapters, replacing only the OS boundary. No real program runs.
    monkeypatch.setattr(places, "windows", lambda: None)
    monkeypatch.setattr(windows, "windows", lambda: None)
    if "SystemRoot" not in os.environ:
        monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
    launch = Mock()
    monkeypatch.setattr(os, "startfile", launch, raising=False)
    model = Mock(side_effect=RuntimeError("Unexpected llama.cpp initialization"))
    monkeypatch.setattr(intelligence, "LocalModel", model)
    w.engine.ai = Mock(wraps=w.engine.ai)

    # Synthetic output of speech recognition; the normal owner and confidence
    # checks remain enabled. No audio capture or real profile is needed.
    owner = np.zeros(256, dtype="f")
    owner[0] = 1
    monkeypatch.setattr(w.profile, "load", lambda: owner)
    yield w, launch, model, owner
    w.quit()
    db.close()


def request(window, qtbot, source, phrase):
    w, _, _, owner = window
    turn = w.turn
    if source == "local":
        w.entry.setText(phrase)
        qtbot.keyClick(w.entry, Qt.Key_Return)
        assert not w.entry.text()
    else:
        text = ("аки " if source == "continuous" else "") + phrase.lower().strip("?")
        w.heard(
            source,
            None,
            {
                "text": text,
                "result": [{"word": word, "conf": 1.0} for word in text.split()],
                "spk": owner.copy(),
                "spk_frames": 120,
            },
        )
    qtbot.waitUntil(lambda: w.turn > turn and not w.busy)
    return w.reply.text()


@pytest.mark.parametrize("state", ("disabled", "missing", "corrupt"))
@pytest.mark.parametrize("source", ("local", "once", "continuous"))
def test_commands_never_reach_gguf_in_main_window(window, qtbot, state, source):
    w, launch, model, _ = window
    w.db.set("llm", "Отключена" if state == "disabled" else KEY)
    if state == "corrupt":
        folder = w.db.root / "models"
        folder.mkdir(exist_ok=True)
        (folder / CAT[KEY].file).write_bytes(b"truncated gguf")

    assert re.fullmatch(r"\d\d:\d\d", request(window, qtbot, source, "Который час?"))
    launch.assert_not_called()
    assert "блокнот" in request(window, qtbot, source, "Открой Блокнот").lower()
    assert (
        "диспетчер задач"
        in request(window, qtbot, source, "Открой Диспетчер задач").lower()
    )
    system = Path(os.environ["SystemRoot"]) / "System32"
    assert launch.call_args_list == [
        call(system / "notepad.exe"),
        call(system / "Taskmgr.exe"),
    ]
    w.engine.ai.assert_not_called()
    model.assert_not_called()


@pytest.mark.parametrize("source", ("local", "once", "continuous"))
def test_local_failure_is_reported_instead_of_trying_chat(window, qtbot, source):
    w, launch, model, _ = window
    w.db.set("llm", KEY)
    launch.side_effect = FileNotFoundError("Блокнот недоступен")
    answer = request(window, qtbot, source, "Открой Блокнот")
    assert "Блокнот недоступен" in answer
    assert "GGUF" not in answer
    launch.assert_called_once()
    w.engine.ai.assert_not_called()
    model.assert_not_called()


@pytest.mark.parametrize("source", ("once", "continuous"))
def test_unrecognized_voice_clarifies_and_free_text_keeps_chat(window, qtbot, source):
    w, launch, model, _ = window
    w.db.set("llm", KEY)
    w.engine.ai.side_effect = RuntimeError("GGUF: тестовый сбой")
    phrase = "Который щас"
    assert "Уточните" in request(window, qtbot, source, phrase)
    w.engine.ai.assert_not_called()
    assert not w.engine.chat.history
    assert "voice · unknown · уточнение" in [row[1] for row in w.db.rows("event")]
    assert "тестовый сбой" in request(window, qtbot, "local", phrase)
    w.engine.ai.assert_called_once_with(phrase)
    assert "local · dialog · RuntimeError" in [row[1] for row in w.db.rows("event")]
    launch.assert_not_called()
    model.assert_not_called()


@pytest.mark.parametrize("source", ("local", "once", "continuous"))
def test_typo_and_sleep_stay_local(window, qtbot, source):
    w, launch, model, _ = window
    assert "диспетчер задач" in request(window, qtbot, source, "Открой диспечер задач")
    launch.assert_called_once_with(
        Path(os.environ["SystemRoot"]) / "System32/Taskmgr.exe"
    )
    assert "Спящий режим" in request(window, qtbot, source, "Усни")
    assert w.engine.sleeping
    assert "Слушаю" in request(window, qtbot, "continuous", "Проснись")
    assert not w.engine.sleeping
    w.engine.ai.assert_not_called()
    model.assert_not_called()


@pytest.mark.parametrize("spoken", ("дискорд", "де с карты", "ди с карты", "дисконт"))
def test_discord_launch_and_switch_require_the_right_target(
    window, qtbot, monkeypatch, spoken
):
    from aki import window_actions

    w, launch, model, _ = window
    monkeypatch.setattr(windows, "scan", lambda: {"discord": "Discord.lnk"})
    app = Mock(return_value="Выбран Discord")
    monkeypatch.setattr(w.engine.catalog, "launch", app)
    answer = request(window, qtbot, "continuous", "Открой " + spoken)
    if spoken != "дискорд":
        assert "Уточните" in answer and "discord" in answer
        app.assert_not_called()
        answer = request(window, qtbot, "continuous", "Выбери номер один")
    assert "Discord" in answer
    assert app.call_count == 1 and app.call_args.args[0].path == "Discord.lnk"

    target = window_actions.Target(77, 101, "Домой", "discord", "Chrome_WidgetWin_1")
    other = window_actions.Target(88, 102, "Discord", "chrome", "Chrome_WidgetWin_1")
    monkeypatch.setattr(window_actions, "visible", lambda: [other, target])
    activate = Mock()
    monkeypatch.setattr(window_actions, "activate", activate)
    confirm = Mock(return_value=False)
    monkeypatch.setattr(w.engine, "confirm", confirm)
    switch = "Переключись на " + spoken
    assert "Отменено" in request(window, qtbot, "continuous", switch)
    assert (
        confirm.call_args.args[0] == 2
        and "discord • Домой" in confirm.call_args.args[1]
    )
    activate.assert_not_called()
    confirm.return_value = True
    assert "Окно выбрано" in request(window, qtbot, "once", switch)
    activate.assert_called_once_with(target)
    launch.assert_not_called()
    w.engine.ai.assert_not_called()
    model.assert_not_called()


def test_uncertain_spoken_name_is_not_an_alias_for_typed_text(
    window, qtbot, monkeypatch
):
    from aki import window_actions

    w, launch, model, _ = window
    monkeypatch.setattr(windows, "scan", lambda: {"discord": "Discord.lnk"})
    assert "не найдена" in request(window, qtbot, "local", "Открой дисконт")
    targets = [
        window_actions.Target(77, 101, "Домой", "discord", "Chrome_WidgetWin_1"),
        window_actions.Target(88, 102, "Скидки", "дисконт", "Other"),
    ]
    monkeypatch.setattr(window_actions, "visible", lambda: targets)
    activate = Mock()
    monkeypatch.setattr(window_actions, "activate", activate)
    assert "несколько" in request(window, qtbot, "continuous", "Переключись на дисконт")
    activate.assert_not_called()
    launch.assert_not_called()
    w.engine.ai.assert_not_called()
    model.assert_not_called()
