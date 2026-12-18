"""Target play and pause separately on the Windows media session.

Use the OS-selected player only. Sending a toggle after an explicit play/pause
request could invert playback or repeat an operation that timed out.
"""

import asyncio
from .storage import SECRET


async def direct(action, manager, states):
    """Take only the internal action name. Keep media metadata as untrusted text."""
    current = (await manager.request_async()).get_current_session()
    if current is None:
        raise ValueError("Нет активного плеера. Откройте музыку или видео.")
    if action == "title":
        info = await current.try_get_media_properties_async()
        parts = (" ".join((s or "").split())[:130] for s in (info.artist, info.title))
        text = " — ".join(dict.fromkeys(s for s in parts if s))
        if not text or SECRET.search(text):
            return "Название недоступно."
        return "Сейчас в плеере • " + text

    playback = current.get_playback_info()
    state = playback.playback_status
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
    else:
        raise ValueError("Неизвестная команда плеера.")
    raise ValueError("Плеер отклонил команду. Проверьте воспроизведение.")


def session_command(action):
    """Run on AKI's serialized command worker. No WinRT objects escape its apartment."""
    if action not in {"play", "pause", "title"}:
        raise ValueError("Неизвестная команда плеера.")

    async def request():
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
        )

        async with asyncio.timeout(5):
            return await direct(action, Manager, Status)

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
