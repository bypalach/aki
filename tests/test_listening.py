"""The speaker endpoints and WinRT sessions here are test doubles."""

import asyncio
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from aki import listening, media
from aki.assistant import create
from aki.core import Clarify
from aki.storage import Store

STATES = NS(PLAYING=4, PAUSED=5, STOPPED=3)


@pytest.fixture
def session(tmp_path, monkeypatch):
    controls = NS(
        **{
            "is_" + s + "_enabled": True
            for s in (
                "next",
                "previous",
                "stop",
                "playback_position",
                "playback_rate",
                "shuffle",
            )
        }
    )
    info = NS(controls=controls, playback_status=5)
    selected = NS(
        source_app_user_model_id="Spotify.exe",
        get_playback_info=lambda: info,
        get_timeline_properties=lambda: NS(
            position=timedelta(seconds=45), end_time=timedelta(minutes=2)
        ),
        try_get_media_properties_async=AsyncMock(return_value=NS(album_title="Тест")),
        **{
            "try_" + s + "_async": AsyncMock(return_value=True)
            for s in (
                "skip_next",
                "skip_previous",
                "stop",
                "change_playback_position",
                "change_playback_rate",
                "change_shuffle_active",
                "play",
                "pause",
            )
        },
    )
    sessions = NS(get_sessions=lambda: [selected], get_current_session=lambda: selected)
    manager = NS(request_async=AsyncMock(return_value=sessions))

    def dispatch(action, value=None, player=""):
        return asyncio.run(media.direct(action, manager, STATES, value, player))

    monkeypatch.setattr(media, "session_command", dispatch)
    monkeypatch.setattr(listening.windows, "windows", lambda: None)
    engine = create(Store(tmp_path))
    engine.ai = lambda s: pytest.fail("LLM " + s)
    yield engine, selected, controls
    engine.db.close()


@pytest.mark.parametrize(
    "query,method,args",
    [
        ("Следующий трек", "skip_next", ()),
        ("Предыдущая песня", "skip_previous", ()),
        ("В Spotify продолжи музыку", "play", ()),
        ("Останови плеер", "stop", ()),
        ("Включи перемешивание", "change_shuffle_active", (True,)),
        ("Выключи перемешивание", "change_shuffle_active", (False,)),
        ("Скорость воспроизведения полтора", "change_playback_rate", (1.5,)),
        ("Перемотай вперед на 30 секунд", "change_playback_position", (750000000,)),
        ("Перемотай назад на десять секунд", "change_playback_position", (350000000,)),
        ("Начни трек заново", "change_playback_position", (0,)),
    ],
)
def test_media(session, query, method, args):
    engine, player, _ = session
    result = engine.run(query, "voice")
    assert "подтвердил" in result or "запущено" in result, result
    getattr(player, "try_" + method + "_async").assert_awaited_once_with(*args)


def test_rejected_or_wrong_target(session):
    e, p, controls = session
    controls.is_next_enabled = False
    assert "не поддерживает" in e.run("Следующий трек")
    p.try_skip_next_async.assert_not_awaited()
    assert "однозначно" in e.run("в VLC продолжи воспроизведение")
    p.try_play_async.assert_not_awaited()
    assert "вне записи" in e.run("перемотай назад на 90 секунд")
    p.try_change_playback_position_async.assert_not_awaited()
    assert "Осталось 75" in e.run("позиция воспроизведения")
    assert "Тест" in e.run("назови альбом")
    assert "паузе" in e.run("статус плеера")
    assert "Spotify.exe" in e.run("какой плеер активен")
    assert "Spotify.exe" in e.run("покажи открытые плееры")


def test_output_switch(tmp_path, monkeypatch):
    hp = NS(id="usb", FriendlyName="Headphones (USB)")
    other = NS(id="bt", FriendlyName="Наушники Bluetooth")
    speaker = NS(id="int", FriendlyName="Динамики (Realtek)")
    api = Mock()
    api.GetAllDevices.return_value = [speaker, hp, other]
    api.GetSpeakers.return_value = hp
    api.GetMicrophone.return_value = other
    monkeypatch.setattr(
        listening, "endpoint", lambda: nullcontext((api, NS(eConsole=0, eMultimedia=1)))
    )
    e = create(Store(tmp_path), confirm=Mock(return_value=True))
    e.ai = None
    query = "переключи звук на наушники"
    assert "Несколько" in e.run(query, "voice")
    assert "не найден" in e.run("переключи звук на HDMI")
    api.SetDefaultDevice.assert_not_called()
    api.GetAllDevices.return_value = [hp]
    assert "Headphones" in e.run(query, "voice")
    api.SetDefaultDevice.assert_called_once_with("usb", [0, 1])
    assert e.confirm.call_args.args[0] == 2
    assert "Недоступно" in e.run(query, "phone")
    assert "Headphones" in e.run("куда идет звук")
    assert "Наушники" in e.run("какой микрофон выбран")
    assert "Микрофоны" in e.run("список микрофонов")
    hp.EndpointVolume = NS(
        GetMute=lambda: True, GetMasterVolumeLevelScalar=lambda: 0.57
    )
    assert "57%" in e.run("уровень громкости")
    api.GetAllDevices.return_value = []
    with pytest.raises(Clarify):
        listening.set_output(hp.id)
    assert api.SetDefaultDevice.call_count == 1
    e.db.close()
