"""Microphone availability is independent of whether the user chose to record."""

import os
import threading
from contextlib import contextmanager
from enum import Enum


class Issue(Enum):
    DENIED = (
        "Доступ к микрофону запрещён",
        "Разрешите доступ к микрофону в Windows для устройства и классических приложений. Затем повторите запись.",
    )
    MISSING = (
        "Микрофон не подключён",
        "Микрофон отключён или не найден. Подключите его и проверьте выбранный вход в разделе «Голос».",
    )
    CHANGED = (
        "Вход изменился",
        "Устройство изменилось. Выберите микрофон заново в разделе «Голос».",
    )
    UNAVAILABLE = (
        "Микрофон недоступен",
        "Не удалось открыть вход. Проверьте устройство в «Звуке Windows» и закройте программы с монопольным доступом.",
    )

    def __init__(self, title, hint):
        self.title = title
        self.hint = hint


class InputError(ValueError):
    def __init__(self, issue):
        self.issue = issue
        super().__init__(issue.hint)


def denied():
    """An explicit desktop privacy denial is distinct from no active audio endpoint."""
    if os.name != "nt":
        return False
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for path in (key, key + r"\NonPackaged"):
            try:
                with winreg.OpenKey(hive, path) as entry:
                    value = winreg.QueryValueEx(entry, "Value")[0]
                if str(value).lower() == "deny":
                    return True
            except OSError:
                continue
    return False


def system_snapshot():
    """No recording or prompting. Only counts and explicit Windows privacy flags."""
    if os.name != "nt":
        return None
    import ctypes

    audio = ctypes.windll.winmm
    return denied(), audio.waveInGetNumDevs(), audio.waveOutGetNumDevs()


def classify(exc, default=Issue.UNAVAILABLE):
    if isinstance(exc, InputError):
        return exc.issue
    code = getattr(exc, "winerror", None)
    host = exc.args[2] if len(exc.args) > 2 else None
    if isinstance(host, tuple) and len(host) > 1:
        code = host[1]
    message = str(exc).lower()
    if (
        isinstance(exc, PermissionError)
        or code in (5, -2147024891, 0x80070005)
        or "access denied" in message
        or "access is denied" in message
        or "permission denied" in message
        or denied()
    ):
        return Issue.DENIED
    if (exc.args and exc.args[0] == -9996) or any(
        word in message
        for word in (
            "invalid device",
            "no device",
            "disconnected",
            "device invalidated",
        )
    ):
        return Issue.MISSING
    return default


# PortAudio caches its device table. Never reset it while any capture or
# playback thread may own an open stream, including dictaphone and TTS.
_lock = threading.Lock()
_users = 0


@contextmanager
def audio_session():
    global _users
    with _lock:
        _users += 1
    try:
        yield
    finally:
        with _lock:
            _users -= 1


def inventory(sd, refresh=False):
    with _lock:
        if refresh and os.name == "nt":
            if _users:
                return None
            # sounddevice has no public hot-plug refresh in the pinned build.
            if sd._initialized == 1:
                sd._terminate()
            if not sd._initialized:
                sd._initialize()
        return [
            (i, d["name"], d["max_input_channels"], d["max_output_channels"])
            for i, d in enumerate(sd.query_devices())
        ]
