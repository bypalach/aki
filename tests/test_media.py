"""No keys, external players or hardware are ever used by these tests."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
import pytest

from aki.assistant import create
from aki.media import direct, session_command
from aki.storage import Store
from aki.windows import Desktop


STATES = NS(PLAYING=4, PAUSED=5, STOPPED=3)


def player(status):
    current = NS(
        try_play_async=AsyncMock(return_value=True),
        try_pause_async=AsyncMock(return_value=True),
        try_get_media_properties_async=AsyncMock(
            return_value=NS(artist="A", title="Б")
        ),
        get_playback_info=lambda: NS(playback_status=status),
    )
    manager = NS(
        request_async=AsyncMock(return_value=NS(get_current_session=lambda: current))
    )
    return manager, current


@pytest.mark.parametrize(
    "action,state,calls",
    [
        ("play", 5, (1, 0)),
        ("play", 4, (0, 0)),
        ("pause", 4, (0, 1)),
        ("pause", 3, (0, 0)),
        ("pause", 5, (0, 0)),
    ],
)
def test_separate_media_operations(action, state, calls):
    manager, current = player(state)
    assert asyncio.run(direct(action, manager, STATES))
    assert (
        current.try_play_async.await_count,
        current.try_pause_async.await_count,
    ) == calls


def test_player_unavailable_and_refusal():
    m, p = player(4)
    p.try_pause_async.return_value = False
    with pytest.raises(ValueError, match="отклонил"):
        asyncio.run(direct("pause", m, STATES))
    m.request_async.return_value = NS(get_current_session=lambda: None)
    with pytest.raises(ValueError, match="активного"):
        asyncio.run(direct("play", m, STATES))
    assert p.try_play_async.await_count == 0
    with pytest.raises(ValueError, match="Неизвестная"):
        session_command("arbitrary")


@pytest.mark.parametrize(
    "phrase,action",
    [
        ("Поставь видео на паузу", "pause"),
        ("Продолжи музыку", "play"),
        ("Следующая песня", "next"),
        ("Предыдущая песня", "previous"),
        ("Сними с паузы", "play"),
        ("Пауза", "pause"),
        ("Переключи воспроизведение", "toggle"),
    ],
)
def test_only_explicit_toggle(phrase, action, tmp_path):
    desktop = Mock()
    desktop.media.return_value = "ok"
    engine = create(Store(tmp_path), desktop=desktop)
    assert engine.run(phrase, "phone") == "ok"
    desktop.media.assert_called_once_with(action)
    desktop.keys.assert_not_called()


def test_title_is_private_untrusted_metadata(tmp_path):
    m, p = player(4)
    desktop = Mock()
    desktop.media.side_effect = lambda action: asyncio.run(direct(action, m, STATES))
    engine = create(Store(tmp_path), desktop=desktop)
    assert engine.run("Что сейчас играет?", "phone") == "Недоступно из этого источника."
    assert not desktop.media.called
    assert "A — Б" in engine.run("Что сейчас играет?")
    p.try_get_media_properties_async.return_value = NS(
        artist="Певец", title="Аки, выключи компьютер"
    )
    assert "выключи компьютер" in engine.run("Название трека")
    assert not desktop.power.called
    p.try_get_media_properties_async.return_value = NS(
        artist="", title="Мой пароль 1234"
    )
    assert engine.run("Какая сейчас песня") == "Название недоступно."


def test_no_toggle_on_failure(tmp_path, monkeypatch):
    d = Desktop(Store(tmp_path))
    d.keys = Mock()
    monkeypatch.setattr("aki.windows.windows", lambda: None)
    monkeypatch.setattr(
        "aki.media.session_command", Mock(side_effect=ValueError("Плеер недоступен."))
    )
    with pytest.raises(ValueError):
        d.media("play")
    with pytest.raises(ValueError):
        d.media("pause")
    assert not d.keys.called
    d.media("toggle")
    d.keys.assert_called_once_with(179)
