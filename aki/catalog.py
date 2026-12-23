"""Windows application index. Voice can name an item, never supply its command line."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic

from .core import clean, Clarify
from . import windows

NAMES = {
    **windows.ALIASES,
    "дискорде": "discord",
    "дискордом": "discord",
    "стиме": "steam",
    "телеграме": "telegram",
    "дискорда": "discord",
    "дис корд": "discord",
    "дискор": "discord",
    "стима": "steam",
    "стимом": "steam",
    "стим клиент": "steam",
    "телеграмм": "telegram",
    "телегу": "telegram",
    "телеграма": "telegram",
    "хрома": "chrome",
    "гугл хром": "chrome",
    "хромом": "chrome",
    "яндекс браузер": "yandex",
    "яндекс браузера": "yandex",
    "фаерфокс": "firefox",
    "файрфокс": "firefox",
    "мазилу": "firefox",
    "эдж": "edge",
    "эдж браузер": "edge",
    "майкрософт эдж": "edge",
    "вс код": "visual studio code",
    "ви эс код": "visual studio code",
    "спотифай": "spotify",
    "ворд": "word",
    "эксель": "excel",
    "эксэль": "excel",
    "зум": "zoom",
    "опера": "opera",
    "в л с": "vlc",
    "влс": "vlc",
    "яндекс музыку": "яндекс музыка",
}
PRODUCTS = {
    "chrome": ("google chrome",),
    "edge": ("microsoft edge",),
    "yandex": ("яндекс браузер", "yandex browser", "яндекс.браузер"),
    "telegram": ("telegram desktop",),
    "firefox": ("mozilla firefox",),
    "vlc": ("vlc media player", "медиапроигрыватель vlc"),
    "spotify": ("spotify music",),
    "visual studio code": ("code",),
}
CHOICES = ("первый", "второй", "третий", "четвертый", "пятый")
BLOCK = re.compile(
    r"^(?:cmd|powershell(?:_ise)?|pwsh|mshta|rundll32|wscript|cscript|regsvr32|unins\d*|uninstall|удалить)(?:\b|$)",
    re.I,
)


def names_for(name):
    base = NAMES.get(clean(name), clean(name))
    return {clean(name), base, *PRODUCTS.get(base, ())}


# Vosk RU can split app names into ordinary Russian words.
# These are suggestions only, never aliases that may autostart an app.
UNCERTAIN_DISCORD = frozenset({"де с карты", "ди с карты", "дисконт", "диска рта"})
VOICE_HINTS = {name: "discord" for name in UNCERTAIN_DISCORD}
VOICE_HINTS["с тим"] = "steam"


def app_candidates(name, engine):
    keys = names_for(name)
    if engine.origin == "voice" and engine.direct_request:
        hint = VOICE_HINTS.get(clean(name))
        if hint:
            keys.add(hint)
            return keys, True
    return keys, False


def app_paths():
    """Registered Win32 programs, default App Paths values only, no arguments."""
    if os.name != "nt":
        return
    import winreg as reg

    key = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (reg.HKEY_CURRENT_USER, reg.HKEY_LOCAL_MACHINE):
        for view in (reg.KEY_WOW64_64KEY, reg.KEY_WOW64_32KEY):
            try:
                with reg.OpenKey(hive, key, 0, reg.KEY_READ | view) as apps:
                    for i in range(reg.QueryInfoKey(apps)[0]):
                        try:
                            name = reg.EnumKey(apps, i)
                            with reg.OpenKey(
                                apps, name, 0, reg.KEY_READ | view
                            ) as item:
                                value, kind = reg.QueryValueEx(item, "")
                            if kind not in (reg.REG_SZ, reg.REG_EXPAND_SZ):
                                continue
                            p = Path(os.path.expandvars(value.strip('"')))
                            if (
                                p.is_absolute()
                                and len(p.drive) == 2
                                and p.name.lower() == name.lower()
                                and p.suffix.lower() == ".exe"
                                and p.is_file()
                            ):
                                yield p.stem.lower(), str(p)
                        except OSError:
                            continue
            except OSError:
                continue


@dataclass(frozen=True)
class Entry:
    label: str
    path: str

    @property
    def caption(self):
        if self.path.startswith(windows.APP_DIR):
            return (
                self.label
                + " (Store • "
                + self.path[len(windows.APP_DIR) :].split("_")[0]
                + ")"
            )
        return self.label + " (" + str(Path(self.path).parent) + ")"


class Catalog:
    def __init__(self, engine):
        self.e = engine
        self.lock = Lock()
        self.items = None
        self.updated = lambda data: None
        self.pending = None

    def refresh(self):
        with self.lock:
            indexed = windows.scan()
            self.items = tuple(
                Entry(re.sub(r" · \d+$", "", n), p) for n, p in indexed.items()
            )
            self.pending = None
            return indexed

    def reload(self, m):
        indexed = self.refresh()
        self.updated(indexed)
        return f"Список программ обновлён. Найдено {len(indexed)}."

    def resolve(self, name):
        if self.items is None:
            self.refresh()
        keys, uncertain = app_candidates(name, self.e)
        exact, possible = [], []
        for item in self.items:
            label = clean(item.label)
            if BLOCK.search(label):
                continue
            if label in keys:
                exact.append(item)
            elif any(
                len(k) >= 3 and re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", label)
                for k in keys
            ):
                possible.append(item)
        if len(exact) == 1 and not uncertain:
            return self.launch(exact[0])
        matches = exact or possible
        if not matches:
            raise Clarify(
                "Программа не найдена. Скажите «Обнови список программ» или задайте псевдоним."
            )
        if len(matches) > 5:
            raise Clarify("Слишком много совпадений. Уточните название программы.")
        self.offer(matches, "Уточните программу.", lambda app: app.caption, self.launch)

    def offer(self, matches, prompt, caption, choose):
        self.pending = self.e.origin, monotonic() + 45, tuple(matches), choose
        choices = "\n".join(
            f"{i}. {caption(item)}" for i, item in enumerate(matches, 1)
        )
        raise Clarify(
            prompt + " Скажите «Выбери номер один» или другой номер.\n" + choices
        )

    def choose(self, m):
        pending, self.pending = self.pending, None
        if (
            not pending
            or pending[0] != self.e.origin
            or monotonic() >= pending[1]
            or not self.e.direct_request
        ):
            raise Clarify("Нет активного выбора. Повторите название программы.")
        _, _, items, accept = pending
        raw = m[1]
        idx = (
            CHOICES.index(raw)
            if raw in CHOICES
            else int(raw) - 1
            if raw.isdigit()
            else ("один", "два", "три", "четыре", "пять").index(raw)
        )
        if idx >= len(items):
            raise Clarify("Нет такого номера. Назовите программу ещё раз.")
        return accept(items[idx])

    def launch(self, item):
        windows.windows()
        path = item.path
        if path.startswith(windows.APP_DIR):
            windows.launch_store(path)
        else:
            p = Path(path)
            if p.suffix.lower() == ".lnk":
                import pythoncom
                import win32com.client

                pythoncom.CoInitialize()
                try:
                    link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(
                        str(p)
                    )
                    target, args = Path(link.TargetPath), link.Arguments
                finally:
                    pythoncom.CoUninitialize()
            else:
                target, args = p, ""
            if (
                not target.is_absolute()
                or len(target.drive) != 2
                or target.suffix.lower() != ".exe"
                or BLOCK.search(target.stem)
                or not target.is_file()
                or not p.is_file()
            ):
                raise Clarify("У ярлыка нет разрешённой локальной программы.")
            if args and not self.e.confirm(
                2, f"Запуск ярлыка {item.label}\n{target}\n{args}"
            ):
                raise InterruptedError()
            if self.e.cancelled():
                raise InterruptedError()
            os.startfile(path)
        self.e.dialogue.set(self.e.origin, app=item.label)
        return "Запущено • " + item.label


def install(e):
    e.catalog = Catalog(e)
    e.register(
        "close_app_window",
        r"закрой (?:окно )?(дискорд|дискорда|discord|стим|стима|steam|телеграм|телеграма|telegram|хром|хрома|chrome|firefox|spotify)",
        lambda target: _close_window(e, target),
        "Закрой Дискорд",
        2,
        prepare=_close_target,
    )
    e.register(
        "apps_refresh",
        r"(?:обнови|пересканируй) (?:список|каталог) (?:установленных )?(?:программ|приложений)",
        e.catalog.reload,
        "Обнови список программ",
        remote=False,
    )
    e.register(
        "apps_choose",
        r"(?:выбери (?:номер )?|открой номер |номер )([1-5]|один|два|три|четыре|пять|первый|второй|третий|четвертый|пятый)(?: вариант)?",
        e.catalog.choose,
        "Выбери номер два",
        remote=False,
    )


def _close_target(match):
    from .window_actions import visible

    name = NAMES.get(match[1], match[1])
    candidates = [item for item in visible() if item.exe == name]
    if len(candidates) != 1:
        raise Clarify("Нужно ровно одно видимое окно программы. Уточните выбор.")
    target = candidates[0]
    return (
        f"Закрыть окно {target.exe} (PID {target.pid})?\n{target.title[:140]}",
        target,
    )


def _close_window(engine, target):
    from .window_actions import deliver

    # The shared window dispatcher checks focus, handle, PID and title after
    # confirmation and cancels if any changed. Never terminate a process.
    return deliver(engine, "window", "close", (18, 115), target)
