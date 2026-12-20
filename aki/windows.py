"""Windows adapters accept known actions and locally selected app paths only."""

import os, subprocess, ctypes, webbrowser, re
from .windows_info import query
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
    "пауза": "pause",
    "на паузу": "pause",
    "поставь на паузу": "pause",
    "приостанови воспроизведение": "pause",
    "поставь музыку на паузу": "pause",
    "поставь видео на паузу": "pause",
    "продолжи воспроизведение": "play",
    "возобнови воспроизведение": "play",
    "сними с паузы": "play",
    "продолжи видео": "play",
    "поставь музыку": "play",
    "включи музыку": "play",
    "продолжи музыку": "play",
    "переключи воспроизведение": "toggle",
    "следующий трек": "next",
    "предыдущий трек": "previous",
    "переключи трек": "next",
    "следующая песня": "next",
    "предыдущая песня": "previous",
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


APP_ID = re.compile(r"[a-zA-Z0-9.-]{1,100}_[a-zA-Z0-9]{13}![a-zA-Z0-9.-]{1,100}")
APP_DIR = "shell:AppsFolder" + chr(92)


def scan():
    from .catalog import app_paths

    found = {}
    paths = set()

    def add(name, path):
        if path.casefold() in paths:
            return
        paths.add(path.casefold())
        label = name
        index = 1
        while label in found:
            index += 1
            label = f"{name} · {index}"
        found[label] = path

    for env in ("ProgramData", "APPDATA"):
        if env not in os.environ:
            continue
        root = Path(os.environ[env]) / "Microsoft/Windows/Start Menu/Programs"
        for p in root.rglob("*.lnk"):
            add(p.stem.lower(), str(p))
    # Include packaged Store applications even if the Start menu has no .lnk file.
    items = query("apps") or []
    for item in items if isinstance(items, list) else [items]:
        app_id = item.get("AppID") or ""
        name = (item.get("Name") or "").strip().lower()
        if name and APP_ID.fullmatch(app_id):
            add(name, APP_DIR + app_id)
    for name, path in app_paths():
        add(name, path)
    return found


def launch_store(path):
    if not path.startswith(APP_DIR) or not APP_ID.fullmatch(path[len(APP_DIR) :]):
        raise ValueError("Некорректная регистрация Store.")
    explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
    subprocess.Popen([str(explorer), path])


def windows():
    if os.name != "nt":
        raise RuntimeError("Команда доступна в Windows.")


def preferred_browser(db):
    """Return only an executable explicitly registered under a preferred browser name."""
    if os.name != "nt":
        return None
    paths = db.get("apps", {})
    for _, body, *_ in db.rows("memory"):
        m = re.fullmatch(r"(?:мой )?любимый браузер (.+)", body.lower().strip(" .!?"))
        if m:
            key = m[1].strip()
            value = paths.get(key, paths.get(ALIASES.get(key)))
            if not value or value.startswith(APP_DIR):
                return None
            path = Path(value)
            if path.is_file() and path.suffix.lower() == ".lnk":
                import pythoncom

                pythoncom.CoInitialize()
                try:
                    import win32com.client

                    shortcut = win32com.client.Dispatch("WScript.Shell").CreateShortcut(
                        str(path)
                    )
                    path = Path(shortcut.TargetPath)
                except Exception:
                    return None
                finally:
                    pythoncom.CoUninitialize()
            if (
                path.name.lower()
                in (
                    "chrome.exe",
                    "brave.exe",
                    "msedge.exe",
                    "opera.exe",
                    "firefox.exe",
                    "vivaldi.exe",
                )
                and path.is_file()
            ):
                return path
            return None
    return None


class Desktop:
    needs_focus = True

    def __init__(self, db):
        self.db = db
        self.found = {}

    def site(self, url):
        from .basic import safe_url

        safe_url(url)
        preferred = preferred_browser(self.db)
        if preferred:
            subprocess.Popen([str(preferred), url])
            return "Открыто в браузере."
        if not webbrowser.open_new_tab(url):
            raise RuntimeError("Браузер недоступен.")
        return "Открыто в браузере."

    def app(self, name):
        windows()
        apps = self.db.get("apps", {})
        if name not in apps:
            name = ALIASES.get(name, name)
        path = apps.get(name)
        if path and path.startswith(APP_DIR) and APP_ID.fullmatch(path[len(APP_DIR) :]):
            launch_store(path)
        elif (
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

    def media(self, action):
        windows()
        keys = {"toggle": 179, "next": 176, "previous": 177}
        if action in keys:
            return self.keys(keys[action])
        from .media import session_command

        return session_command(action)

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
