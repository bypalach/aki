"""Fake OS boundaries. No window activation, screenshot or real keyboard input."""

from unittest.mock import Mock
import pytest
from aki import window_actions as wa
from aki.assistant import create
from aki.core import Clarify
from aki.storage import Store

CHROME = wa.Target(1, 123, "Пример", "chrome", "Chrome_WidgetWin_1")
EXPLORER = wa.Target(2, 124, "Загрузки", "explorer", "CabinetWClass")
DISCORD = wa.Target(3, 125, "Чат", "discord", "Chrome_WidgetWin_1")
FIREFOX = wa.Target(4, 126, "Новости", "firefox", "MozillaWindowClass")


@pytest.fixture
def engine(tmp_path, monkeypatch):
    e = create(Store(tmp_path), confirm=Mock(return_value=True), desktop=Mock())
    e.ai = lambda s: pytest.fail("LLM " + s)
    monkeypatch.setattr(wa, "visible", lambda: [CHROME, EXPLORER, DISCORD, FIREFOX])
    monkeypatch.setattr(
        wa.control, "target_window", lambda: (DISCORD.hwnd, DISCORD.title)
    )
    monkeypatch.setattr(wa, "activate", Mock())
    monkeypatch.setattr(wa, "inspect_window", lambda h: {1: CHROME, 4: FIREFOX}[h])
    monkeypatch.setattr(wa, "monitor", Mock(side_effect=iter(range(20))))
    monkeypatch.setattr(wa, "time", Mock())
    yield e
    e.db.close()


def test_registry(engine):
    for group, actions, prefix in (
        ("browser_", {**wa.SCOPED, **wa.BROWSER}, "В Chrome "),
        ("desk_", wa.EXPLORER, "В проводнике "),
        ("desk_", wa.WINDOW, ""),
        ("desk_", wa.GLOBAL, ""),
    ):
        for key, (phrases, chord) in actions.items():
            skill = engine.skills[group + key]
            assert skill.level >= 2 and not skill.remote
            for phrase in phrases.split("|"):
                query = prefix + phrase
                assert engine.match(query)[0] is skill, query
                result = engine.run(query, "voice")
                assert "передана" in result, (query, result)
                engine.desktop.keys.assert_called_once_with(*chord)
                engine.desktop.keys.reset_mock()
            assert "Недоступно" in engine.run(skill.example, "phone")
            assert "Недоступно" in engine.run(skill.example, "model")
            engine.desktop.keys.assert_not_called()


def test_targeted_switch_and_pronoun(engine):
    assert "discord" in engine.run("переключись на дискорд")
    wa.activate.assert_called_with(DISCORD)
    engine.run("в хроме открой новую вкладку")
    wa.activate.assert_called_with(CHROME)
    engine.run("теперь там открой историю")
    wa.activate.assert_called_with(CHROME)
    engine.desktop.keys.assert_called_with(17, 72)
    engine.run("в Firefox открой окно инкогнито")
    wa.activate.assert_called_with(FIREFOX)
    engine.desktop.keys.assert_called_with(17, 16, 80)
    assert "Уточните" in engine.run("там открой историю", "voice")


def test_dont_send_keys_into_wrong_window(engine, monkeypatch):
    assert "не поддерживается" in engine.run("в Дискорде открой новую вкладку")
    assert "не найдено" in engine.run("в Edge открой историю")
    monkeypatch.setattr(wa, "visible", lambda: [CHROME, CHROME])
    assert "несколько" in engine.run("в Chrome открой новую вкладку")
    monkeypatch.setattr(wa, "visible", lambda: [DISCORD])
    assert "не найдено" in engine.run("в Chrome открой историю")
    assert "пропущены" in engine.run("переключись на Chrome и открой новую вкладку")
    wa.activate.assert_not_called()
    engine.desktop.keys.assert_not_called()


def test_confirmation_focus_and_monitor(engine, monkeypatch):
    engine.confirm.return_value = False
    assert "Отменено" in engine.run("В хроме открой историю")
    wa.activate.assert_not_called()
    engine.confirm.return_value = True
    wa.activate.side_effect = Clarify("Фокус изменился")
    assert "Фокус" in engine.run("В хроме открой историю")
    monkeypatch.setattr(
        wa, "monitor", Mock(side_effect=Clarify("Второй монитор не найден"))
    )
    assert "Второй" in engine.run("Перенеси окно на другой монитор")
    engine.desktop.keys.assert_not_called()


def test_unsupported_browser_and_anchored_reference(engine, monkeypatch):
    assert "секреты" in engine.run("в хроме открой секретную панель")
    assert "не поддерживается" in engine.run("в хроме открой левую панель")
    assert "Уточните" in engine.run("открой там историю")
    engine.run("в хроме открой новую вкладку")
    engine.run("а теперь открой там историю")
    engine.desktop.keys.assert_called_with(17, 72)
    engine.desktop.keys.reset_mock()
    monkeypatch.setattr(
        wa,
        "visible",
        lambda: [wa.Target(1, 123, "Другая вкладка", "chrome", "Chrome_WidgetWin_1")],
    )
    assert "не найдено" in engine.run("там открой историю")
    engine.desktop.keys.assert_not_called()
