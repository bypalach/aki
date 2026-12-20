"""Target play and pause separately on the Windows media session.

Use the OS-selected player only. Sending a toggle after an explicit play/pause
request could invert playback or repeat an operation that timed out.
"""

import asyncio
from datetime import datetime, timezone
from .core import Clarify
from .storage import SECRET


# Exact registered player identities. Never guess by the order of sessions.
PLAYERS = {
    "spotify": {
        "spotify",
        "spotify.exe",
        "spotifyab.spotifymusic_zpdnekdrzrea0!spotify",
    },
    "vlc": {"vlc", "vlc.exe", "videolan.vlc"},
    "медиаплеере": {"microsoft.zunemusic_8wekyb3d8bbwe!microsoft.zunemusic"},
}
ACTIONS = {
    "play",
    "pause",
    "title",
    "next",
    "previous",
    "stop",
    "shuffle",
    "ordered",
    "speed",
    "seek",
    "start",
    "position",
    "status",
    "player",
    "album",
    "players",
}


def seconds(session, info, states):
    timeline = session.get_timeline_properties()
    pos = timeline.position.total_seconds()
    end = timeline.end_time.total_seconds()
    if end <= 0:
        raise Clarify("Плеер не сообщил длительность.")
    if info.playback_status == states.PLAYING:
        delta = datetime.now(timezone.utc) - timeline.last_updated_time
        pos += max(0, delta.total_seconds()) * (info.playback_rate or 1)
    return min(end, max(0, pos)), end


def label(raw):
    text = " ".join(raw.split())[:130] if raw else ""
    if not text or SECRET.search(text):
        raise Clarify("Плеер не сообщил безопасное название.")
    return text


async def direct(action, manager, states, value=None, player=""):
    """Take only the internal action name. Keep media metadata as untrusted text."""
    sessions = await manager.request_async()
    if action == "players":
        found = list(
            dict.fromkeys(
                label(s.source_app_user_model_id) for s in sessions.get_sessions()
            )
        )
        return (
            "Медиасеансы • " + ", ".join(found[:10])
            if found
            else "Нет активных медиасеансов."
        )
    if player:
        matches = [
            s
            for s in sessions.get_sessions()
            if s.source_app_user_model_id.casefold() in PLAYERS.get(player, ())
        ]
        if len(matches) != 1:
            raise Clarify("Не удалось однозначно найти медиасеанс этой программы.")
        current = matches[0]
    else:
        current = sessions.get_current_session()
    if current is None:
        raise ValueError("Нет активного плеера. Откройте музыку или видео.")
    if action == "player":
        return "Активный плеер • " + label(current.source_app_user_model_id)
    if action == "album":
        props = await current.try_get_media_properties_async()
        return "Альбом • " + label(props.album_title)
    if action == "title":
        info = await current.try_get_media_properties_async()
        parts = (" ".join((s or "").split())[:130] for s in (info.artist, info.title))
        text = " — ".join(dict.fromkeys(s for s in parts if s))
        if not text or SECRET.search(text):
            return "Название недоступно."
        return "Сейчас в плеере • " + text

    playback = current.get_playback_info()
    state = playback.playback_status
    if action == "status":
        return (
            "Идёт воспроизведение."
            if state == states.PLAYING
            else ("На паузе." if state == states.PAUSED else "Воспроизведение не идёт.")
        )
    if action == "position":
        pos, end = seconds(current, playback, states)
        return f"Прошло {int(pos)} с из {int(end)} с. Осталось {int(end - pos)} с."
    if action == "pause":
        if state in (states.PAUSED, states.STOPPED):
            return "Воспроизведение уже приостановлено."
        if await current.try_pause_async():
            return "Пауза."
    elif action == "play":
        if state == states.PLAYING:
            return "Воспроизведение уже идёт."
        if await current.try_play_async():
            return "Воспроизведение запущено."
    elif action in (
        "next",
        "previous",
        "stop",
        "shuffle",
        "ordered",
        "speed",
        "seek",
        "start",
    ):
        capability = {
            "shuffle": "shuffle",
            "ordered": "shuffle",
            "speed": "playback_rate",
            "seek": "playback_position",
            "start": "playback_position",
        }.get(action, action)
        if not getattr(playback.controls, "is_" + capability + "_enabled", False):
            raise Clarify("Плеер не поддерживает это действие.")
        if action in ("seek", "start"):
            if action == "seek" and (type(value) != int or not 1 <= abs(value) <= 600):
                raise Clarify("Назовите от 1 до 600 секунд.")
            pos, end = seconds(current, playback, states)
            wanted = 0 if action == "start" else pos + value
            if not 0 <= wanted < end:
                raise Clarify("Позиция вне записи.")
            ok = await current.try_change_playback_position_async(
                round(wanted * 10_000_000)
            )
        elif action == "speed":
            if value not in (0.5, 1.0, 1.25, 1.5, 2.0):
                raise Clarify("Уточните скорость воспроизведения.")
            ok = await current.try_change_playback_rate_async(float(value))
        elif action in ("shuffle", "ordered"):
            ok = await current.try_change_shuffle_active_async(action == "shuffle")
        elif action == "stop":
            ok = await current.try_stop_async()
        elif action == "next":
            ok = await current.try_skip_next_async()
        else:
            ok = await current.try_skip_previous_async()
        if ok:
            return "Плеер подтвердил действие."
    else:
        raise ValueError("Неизвестная команда плеера.")
    raise ValueError("Плеер отклонил команду. Проверьте воспроизведение.")


def session_command(action, value=None, player=""):
    """Run on AKI's serialized command worker. No WinRT objects escape its apartment."""
    if action not in ACTIONS:
        raise ValueError("Неизвестная команда плеера.")

    async def request():
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
        )

        async with asyncio.timeout(5):
            return await direct(action, Manager, Status, value, player)

    try:
        import winrt.runtime as runtime

        runtime.init_apartment(runtime.ApartmentType.MULTI_THREADED)
        try:
            return asyncio.run(request())
        finally:
            runtime.uninit_apartment()
    except TimeoutError:
        raise ValueError("Плеер не ответил. Проверьте его состояние.") from None
    except (OSError, RuntimeError, ImportError, AttributeError):
        raise ValueError(
            "Служба управления плеером недоступна. Для общей медиаклавиши скажите «Переключи воспроизведение»."
        ) from None
