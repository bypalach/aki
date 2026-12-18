"""Windows adapters accept known actions and locally selected app paths only."""

import os, subprocess, ctypes, webbrowser
from pathlib import Path

APPS = {
    "блокнот": "notepad.exe",
    "калькулятор": "calc.exe",
    "проводник": "explorer.exe",
    "параметры": "ms-settings:",
    "настройки windows": "ms-settings:",
}
ALIASES = {
    "дискорд": "discord",
    "стим": "steam",
    "телеграм": "telegram",
    "хром": "chrome",
    "питон": "python",
    "пайчарм": "pycharm",
}
MEDIA = {
    "пауза": 179,
    "поставь на паузу": 179,
    "продолжи воспроизведение": 179,
    "поставь музыку": 179,
    "следующий трек": 176,
    "предыдущий трек": 177,
    "переключи трек": 176,
}
KEYS = {
    "новая вкладка": (17, 84),
    "открой новую вкладку": (17, 84),
    "закрой вкладку": (17, 87),
    "следующая вкладка": (17, 9),
    "предыдущая вкладка": (17, 16, 9),
    "обнови страницу": (116,),
    "переключи окно": (18, 9),
    "смени раскладку": (91, 32),
    "следующий рабочий стол": (91, 17, 39),
    "предыдущий рабочий стол": (91, 17, 37),
    "создай рабочий стол": (91, 17, 68),
    "сверни все окна": (91, 68),
}


def scan():
    found = {}
    for env in ("ProgramData", "APPDATA"):
        if env not in os.environ:
            continue
        root = Path(os.environ[env]) / "Microsoft/Windows/Start Menu/Programs"
        for p in root.rglob("*.lnk"):
            found[p.stem.lower()] = str(p)
    return found


def windows():
    if os.name != "nt":
        raise RuntimeError("Команда доступна в Windows.")


class Desktop:
    needs_focus = True

    def __init__(self, db):
        self.db = db
        self.found = {}

    def site(self, url):
        if not webbrowser.open_new_tab(url):
            raise RuntimeError("Браузер недоступен.")
        return "Открыто в браузере."

    def app(self, name):
        windows()
        apps = self.db.get("apps", {})
        if name not in apps:
            name = ALIASES.get(name, name)
        path = apps.get(name)
        if (
            path
            and Path(path).is_file()
            and Path(path).suffix.lower() in (".exe", ".lnk")
        ):
            os.startfile(path)
        elif name in APPS:
            exe = APPS[name]
            base = Path(os.environ["SystemRoot"])
            if exe.endswith(".exe"):
                exe = (base if exe == "explorer.exe" else base / "System32") / exe
            os.startfile(exe)
        elif name == "браузер":
            return self.site("https://www.google.com/")
        else:
            raise ValueError("Добавьте программу в разрешённые приложения.")
        return f"Запущено • {name}"

    def volume(self, value):
        windows()
        import pythoncom

        pythoncom.CoInitialize()
        try:
            from pycaw.pycaw import AudioUtilities

            v = AudioUtilities.GetSpeakers().EndpointVolume
            if value in ("выключи звук", "включи звук", "без звука"):
                v.SetMute(int(value != "включи звук"), None)
                return "Звук включён." if value == "включи звук" else "Звук отключён."
            if not isinstance(value, int):
                value = round(v.GetMasterVolumeLevelScalar() * 100) + (
                    10 if "громче" in value else -10
                )
            value = max(0, min(100, value))
            v.SetMasterVolumeLevelScalar(value / 100, None)
            v.SetMute(0, None)
            return f"Громкость {value}%."
        finally:
            pythoncom.CoUninitialize()

    def keys(self, *keys):
        windows()
        import win32api

        try:
            for k in keys:
                win32api.keybd_event(k, 0, 0, 0)
        finally:
            for k in reversed(keys):
                win32api.keybd_event(k, 0, 2, 0)
        return "Готово."

    def window(self, action):
        windows()
        import win32gui as g

        h = g.GetForegroundWindow()
        if action.startswith("закрой"):
            g.PostMessage(h, 16, 0, 0)
        else:
            g.ShowWindow(h, 6 if action.startswith("сверни") else 3)
        return "Команда передана окну."

    def power(self, action):
        windows()
        if action.startswith("заблокируй"):
            if not ctypes.windll.user32.LockWorkStation():
                raise OSError()
        elif action.startswith("переведи"):
            if not ctypes.windll.powrprof.SetSuspendState(False, False, False):
                raise OSError()
        else:
            exe = Path(os.environ["SystemRoot"]) / "System32/shutdown.exe"
            subprocess.run(
                [
                    str(exe),
                    "/r" if action.startswith("перезагрузи") else "/s",
                    "/t",
                    "0",
                ],
                check=True,
                creationflags=0x08000000,
            )
        return "Команда передана Windows."

    def brightness(self, value):
        windows()
        import screen_brightness_control as sbc

        sbc.set_brightness(value)
        return f"Яркость {value}%."
