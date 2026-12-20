"""Polite requests use existing local actions without changing payloads or permissions."""

from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def e(tmp_path):
    engine = create(Store(tmp_path), desktop=Mock())
    engine.ai = Mock(side_effect=AssertionError("No chat for voice"))
    yield engine
    engine.ai.assert_not_called()
    engine.db.close()


@pytest.mark.parametrize(
    "phrase, name",
    [
        ("Аки, можешь мне открыть диспечер задач?", "place_Taskmgr.exe"),
        ("Аки, запусти-ка, пожалуйста, диспетчера задач", "place_Taskmgr.exe"),
        ("Ты можешь, пожалуйста, показать диспетчер задач?", "place_Taskmgr.exe"),
        ("Аки, зайди-ка в диспетчер задач", "place_Taskmgr.exe"),
        ("Можно зайти в настройки микрофона?", "place_privacy-microphone"),
        ("Переключись, пожалуйста, на дискорд", "desk_switch"),
        ("Переключи меня на Discord", "desk_switch"),
        ("Аки, можешь переключиться на дискорд?", "desk_switch"),
        ("Сможешь переключить меня на Discord?", "desk_switch"),
        ("Скажи, пожалуйста, который сейчас час?", "time"),
        ("Аки, можешь мне подсказать, сколько сейчас времени?", "time"),
        ("Сейчас который час?", "time"),
        ("Аки, сделай-ка, пожалуйста, потише", "sound"),
        ("Можешь поставить на паузу?", "media"),
        ("Можешь свернуть активное окно?", "window"),
        ("Можешь установить громкость на сорок процентов?", "volume"),
    ],
)
def test_variations(e, phrase, name):
    skill, m = e.match(phrase)
    assert skill and skill.name == name
    if name == "desk_switch":
        assert m[1] in ("дискорд", "discord") and skill.level == 2


@pytest.mark.parametrize(
    "phrase", ["Запусти-ка мне Дискорд", "Ты можешь открыть дискорд, пожалуйста?"]
)
def test_target(e, phrase):
    e.desktop.app.return_value = "ok"
    assert e.run("Аки, " + phrase, "voice") == "ok"
    e.desktop.app.assert_called_once_with("дискорд")


@pytest.mark.parametrize("phrase", ["усни", "засни", "ложись спать", "поспи, пожалуйста!"])
def test_assistant_sleep_does_not_suspend_pc(e, phrase):
    assert e.run("Аки, " + phrase, "voice") == "Спящий режим."
    assert e.sleeping
    assert not e.desktop.mock_calls


@pytest.mark.parametrize(
    "phrase",
    [
        "Аки, можешь не открывать дискорд",
        "Аки, не запускай дискорд",
        "можешь не переключаться на дискорд",
        "не усни",
        "ну, можешь рассказать про диспетчер задач?",
        "Аки, сделай как-нибудь",
    ],
)
def test_no_guessing(e, phrase):
    assert e.match(phrase)[0] is None
    assert e.run(phrase, "voice")
    assert not e.sleeping and not e.desktop.mock_calls


def test_payload_preserved_even_at_end_of_sequence(e):
    e.desktop.site.return_value = e.desktop.app.return_value = "ok"
    query = "Короче, можешь открыть Discord и усни, пожалуйста"
    assert e.run("Аки, можешь открыть браузер, найди " + query, "voice") == "ok\nok"
    assert parse_qs(urlsplit(e.desktop.site.call_args.args[0]).query)["q"] == [query]
    assert not e.sleeping


def test_scenario_exact_phrase(e):
    e.scenarios.save(
        dict(
            name="Test",
            phrases=["Давай рабочее утро"],
            steps=["время"],
            reply="Готово",
            condition="Всегда",
            hotkey="",
        )
    )
    assert e.run("Аки, давай рабочее утро", "voice").endswith("Готово")
