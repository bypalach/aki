"""Explicit desktop actions. Preserve the target across the local confirmation dialog."""

import os, sys, subprocess, time
from .basic import choices
from .russian import words
from .windows import windows
from .storage import SECRET


def target_window(match=""):
    windows()
    import win32gui as g, win32process

    candidates = []

    def collect(h, ctx):
        if (
            not g.IsWindowVisible(h)
            or g.GetWindow(h, 4)
            or win32process.GetWindowThreadProcessId(h)[1] == os.getpid()
        ):
            return
        title = g.GetWindowText(h)
        if title and title != "Program Manager" and match.lower() in title.lower():
            candidates.append((h, title))

    g.EnumWindows(collect, None)
    if not candidates:
        raise ValueError("Подходящее окно не найдено.")
    if match and len(candidates) != 1:
        raise ValueError("Окон с таким названием несколько. Уточните заголовок.")
    return candidates[0]


def focus(target):
    import win32gui as g

    h, title = target
    if not g.IsWindow(h) or g.GetWindowText(h) != title:
        raise ValueError("Окно изменилось. Повторите запрос.")
    if g.IsIconic(h):
        g.ShowWindow(h, 9)
    g.SetForegroundWindow(h)
    time.sleep(0.12)
    if g.GetForegroundWindow() != h:
        raise ValueError("Windows не разрешила переключить окно.")


def clipboard(value=None):
    windows()
    import win32clipboard as clip

    clip.OpenClipboard()
    try:
        if value is None:
            if not clip.IsClipboardFormatAvailable(13):
                raise ValueError("В буфере нет текста.")
            data = clip.GetClipboardData(13)
            if SECRET.search(data):
                raise ValueError("Возможные секреты. Чтение отменено.")
            return data[:2000]
        clip.EmptyClipboard()
        if value:
            clip.SetClipboardText(value, 13)
        return "Буфер обновлён."
    finally:
        clip.CloseClipboard()


def autostart(enabled):
    windows()
    import winreg

    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        from pathlib import Path

        args = [
            str(Path(sys.executable).with_name("pythonw.exe")),
            str(Path(__file__).resolve().parent.parent / "main.py"),
        ]
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
    ) as key:
        if enabled:
            winreg.SetValueEx(
                key, "AKI", 0, winreg.REG_SZ, subprocess.list2cmdline(args)
            )
        else:
            try:
                winreg.DeleteValue(key, "AKI")
            except FileNotFoundError:
                pass


def install(e):
    r = e.register

    def cursor(m):
        windows()
        import win32api

        x, y = win32api.GetCursorPos()
        dx, dy = {"вверх": (0, -1), "вниз": (0, 1), "влево": (-1, 0), "вправо": (1, 0)}[
            m[1]
        ]
        n = min(1000, int(m[2] or 100))
        win32api.SetCursorPos((x + n * dx, y + n * dy))
        return "Курсор перемещён."

    def dictate(m):
        clipboard(m[1])
        return e.desktop.keys(17, 86)

    def named(m):
        return e.desktop.window("закрой") if m[1] == "закрой" else "Окно выбрано."

    # PortAudio IDs are zero-based. Windows displays a separate one-based list.
    # Match complete numbers so two unrelated digits cannot become one ID.
    spoken_ids = {words(i): i for i in range(101)}

    def output(m):
        from .voice import devices

        target = int(m[1]) if m[1].isdigit() else spoken_ids[m[1]]
        for i, name, _, channels in devices():
            if i == target and channels:
                e.db.set("output_name", name)
                e.db.set("output", i)
                return "Вывод Silero • " + name
        raise ValueError("Устройство недоступно.")

    def rgb(m):
        try:
            from openrgb import OpenRGBClient
            from openrgb.utils import RGBColor
        except ImportError:
            raise ValueError(
                "Установите openrgb-python и запустите локальный OpenRGB SDK."
            )
        colors = {
            "красная": (255, 0, 30),
            "синяя": (0, 50, 255),
            "белая": (255, 255, 255),
            "выключена": (0, 0, 0),
        }
        c = OpenRGBClient("127.0.0.1", 6742, name="AKI")
        try:
            c.set_color(RGBColor(*colors[m[1]]))
        finally:
            c.disconnect()
        return "Цвет обновлён."

    def home(m):
        import requests, re
        from .basic import safe_url

        base = os.environ.get("AKI_HA_URL", "")
        token = os.environ.get("AKI_HA_TOKEN", "")
        entity = os.environ.get("AKI_HA_LIGHT", "")
        if not token or not re.fullmatch(r"light\.[a-z0-9_]+", entity):
            raise ValueError("Настройте Home Assistant в окружении Windows.")
        action = "turn_on" if m[1] == "включи" else "turn_off"
        url = safe_url(base.rstrip("/") + "/api/services/light/" + action)
        response = requests.post(
            url,
            headers={"Authorization": "Bearer " + token},
            json={"entity_id": entity},
            timeout=6,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise ValueError("Home Assistant не подтвердил команду.")
        return "Команда передана Home Assistant."

    r(
        "cursor",
        r"(?:перемести|сдвинь) курсор (вверх|вниз|влево|вправо)(?: на (\d{1,4}))?",
        cursor,
        "Сдвинь курсор вправо на 100",
        2,
    )
    r(
        "clipread",
        r"прочитай буфер обмена",
        lambda m: clipboard(),
        "Прочитай буфер обмена",
        3,
    )
    r(
        "clipwrite",
        r"скопируй в буфер (.+)",
        lambda m: clipboard(m[1]),
        "Скопируй в буфер текст",
        2,
    )
    r(
        "clipclear",
        "очисти буфер обмена",
        lambda m: clipboard(""),
        "Очисти буфер обмена",
        2,
    )
    r("dictate", r"(?:напечатай|введи текст) (.+)", dictate, "Напечатай привет", 3)
    r(
        "named",
        r"(закрой|выбери) (?:программу|приложение|окно) (.+)",
        named,
        "Выбери окно блокнот",
        2,
    )
    r(
        "output",
        r"вывод голоса (\d{1,3}|" + choices(spoken_ids) + ")",
        output,
        "Вывод голоса 2",
        2,
    )
    r("rgb", r"подсветка (красная|синяя|белая|выключена)", rgb, "Подсветка красная", 2)
    r("home", r"(включи|выключи) свет дома", home, "Включи свет дома", 2)

    def system_output(m):
        windows()
        import pythoncom

        pythoncom.CoInitialize()
        try:
            from pycaw.utils import AudioUtilities, ERole

            devices = AudioUtilities.GetAllDevices(data_flow=0, device_state=1)
            if not devices:
                raise ValueError("Нет активных аудиовыходов.")
            if not m[1]:
                return "\n".join(
                    f"{i + 1} • {d.FriendlyName}" for i, d in enumerate(devices)
                )
            idx = (int(m[1]) if m[1].isdigit() else spoken_ids[m[1]]) - 1
            if not 0 <= idx < len(devices):
                raise ValueError("Уточните номер устройства.")
            d = devices[idx]
            AudioUtilities.SetDefaultDevice(d.id, [ERole.eConsole, ERole.eMultimedia])
            return "Вывод Windows • " + d.FriendlyName
        finally:
            pythoncom.CoUninitialize()

    r(
        "system_output",
        r"устройств[ао] вывода|переключи звук на устройств[ао] (\d\d?|"
        + choices(words(i) for i in range(1, 100))
        + ")",
        system_output,
        "Устройства вывода",
        2,
    )
