"""Shortcuts with an explicit destination and local confirmation.

Every chord and operation is selected by the registry. Window captions are data.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import time

import psutil
from . import control, windows
from .catalog import NAMES, app_candidates
from .core import Clarify, clean

CTRL, ALT, SHIFT, WIN = 17, 18, 16, 91
LEFT, UP, RIGHT, DOWN = 37, 38, 39, 40
BROWSERS = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "хроме": "chrome",
    "кроме": "chrome",
    "гугл хроме": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "эдже": "msedge",
    "firefox": "firefox",
    "фаерфоксе": "firefox",
    "файрфоксе": "firefox",
    "яндекс браузере": "yandex",
    "яндекс браузер": "yandex",
    "yandex": "yandex",
    "brave": "brave",
}
EXE = {
    "edge": "msedge",
    "visual studio code": "code",
    "word": "winword",
    "блокнот": "notepad",
    "проводник": "explorer",
    "discord": "discord",
    "хроме": "chrome",
}
# Keep previous operations addressable inside a specific browser, but don't
# include them in the count of new operations.
SCOPED = {
    "new_tab": ("открой новую вкладку|создай вкладку|новая вкладка", (CTRL, 84)),
    "close_tab": ("закрой вкладку|закрой эту вкладку", (CTRL, 87)),
    "next_tab": (
        "следующая вкладка|переключи вкладку|перейди на следующую вкладку",
        (CTRL, 9),
    ),
    "prev_tab": ("предыдущая вкладка|перейди на предыдущую вкладку", (CTRL, SHIFT, 9)),
    "reload": ("обнови страницу|перезагрузи страницу|обновить страницу", (116,)),
}
BROWSER = {
    "reopen": (
        "верни закрытую вкладку|восстанови вкладку|открой закрытую вкладку",
        (CTRL, SHIFT, 84),
    ),
    "history": ("открой историю|покажи историю браузера", (CTRL, 72)),
    "downloads": ("покажи загрузки|открой список загрузок|открой загрузки", (CTRL, 74)),
    "bookmark": ("добавь страницу в закладки|сохрани закладку", (CTRL, 68)),
    "bookmark_bar": ("переключи панель закладок", (CTRL, SHIFT, 66)),
    "all_bookmarks": ("добавь все вкладки в закладки", (CTRL, SHIFT, 68)),
    "back": ("вернись назад|назад|перейди назад", (ALT, LEFT)),
    "forward": ("перейди вперед|вперед", (ALT, RIGHT)),
    "home": ("перейди на домашнюю страницу|открой домашнюю страницу", (ALT, 36)),
    "location": ("выдели адрес|перейди в адресную строку", (CTRL, 76)),
    "find": ("открой поиск на странице|найди на странице", (CTRL, 70)),
    "find_next": (
        "следующее совпадение|найди следующее совпадение|следующая совпадение",
        (CTRL, 71),
    ),
    "find_prev": (
        "предыдущее совпадение|найди предыдущее совпадение|предыдущие совпадение",
        (CTRL, SHIFT, 71),
    ),
    "zoom_in": ("увеличь масштаб|приблизь страницу", (CTRL, 107)),
    "zoom_out": ("уменьши масштаб|отдали страницу", (CTRL, 109)),
    "zoom_default": (
        "сбрось масштаб|верни обычный масштаб|сбрось масштаба",
        (CTRL, 48),
    ),
    "fullscreen": (
        "переключи полноэкранный режим|переключи полноэкранном режиме",
        (122,),
    ),
    "force_reload": ("обнови без кеша|обнови страницу без кэша", (CTRL, 116)),
    "new_window": ("открой новое окно|создай новое окно", (CTRL, 78)),
    "private": ("открой окно инкогнито|открой приватное окно", (CTRL, SHIFT, 78)),
    "print": ("открой диалог печати|покажи параметры печати", (CTRL, 80)),
    "save": ("открой диалог сохранения страницы|сохрани страницу как", (CTRL, 83)),
    "source": ("покажи исходный код страницы", (CTRL, 85)),
    "last_tab": (
        "перейди на последнюю вкладку|выбери последнюю вкладку|перейти на последнюю вкладку",
        (CTRL, 57),
    ),
}
EXPLORER = {
    "parent": ("поднимись на уровень выше|открой родительскую папку", (ALT, UP)),
    "folder_path": ("выдели путь к папке|выдели путь к папки|выдели путь", (ALT, 68)),
    "folder_search": (
        "начни поиск в папке|начни поиск в папки|перейди к поиску",
        (CTRL, 69),
    ),
    "properties": ("покажи свойства|открой свойства выделенного", (ALT, 13)),
    "new_folder": (
        "начни создание папки|создай новую папку|начни создания папки",
        (CTRL, SHIFT, 78),
    ),
    "rename": ("начни переименование|переименуй выделенное", (113,)),
    "preview": ("переключи область просмотра", (ALT, 80)),
    "details": ("переключи область сведений", (ALT, SHIFT, 80)),
    "copy_path": (
        "скопируй путь к выделенному|скопируй путь к файлу",
        (CTRL, SHIFT, 67),
    ),
    "icons": ("покажи крупные значки", (CTRL, SHIFT, 50)),
    "table": ("переключи на таблицу|покажи таблицей", (CTRL, SHIFT, 54)),
    "refresh": ("обнови содержимое папки|обнови папку", (116,)),
}
# No shell command, clipboard contents or user-provided keys are sent.
WINDOW = {
    "monitor": (
        "перенеси окно на другой монитор|перемести окно на другой монитор|перенеси окно на другой монитора|перемести окно на правый монитор",
        (WIN, SHIFT, RIGHT),
    ),
    "monitor_left": (
        "перемести окно на левый монитор|перенеси окно на монитор слева",
        (WIN, SHIFT, LEFT),
    ),
    "snap_left": (
        "прикрепи окно слева|при крепи окно слева|прижми окно влево",
        (WIN, LEFT),
    ),
    "snap_right": (
        "прикрепи окно справа|при крепи окно справа|прижми окно вправо",
        (WIN, RIGHT),
    ),
    "snap_top": ("прикрепи окно сверху|при крепи окно сверху", (WIN, ALT, UP)),
    "snap_bottom": ("прикрепи окно снизу|при крепи окно снизу", (WIN, ALT, DOWN)),
    "layout": ("покажи макеты привязки|открой макеты окон", (WIN, 90)),
    "min_others": ("сверни остальные окна|оставь только это окно", (WIN, 36)),
    "vertical": ("растяни окно по высоте|растени окно по высоте", (WIN, SHIFT, UP)),
    "system_menu": ("открой меню окна", (ALT, 32)),
    "history_clip": ("покажи историю буфера|открой журнал буфера обмена", (WIN, 86)),
    "emojis": ("открой панель эмодзи|покажи смайлики|открой панель эмоций", (WIN, 190)),
    "select_all": ("выдели все в окне|выдели все", (CTRL, 65)),
    "copy": ("скопируй выделенное|скопируй выделенный текст", (CTRL, 67)),
    "capture_window": ("скопируй снимок окна|сделай скриншот окна в буфер", (ALT, 44)),
}
GLOBAL = {
    "tasks": ("покажи все рабочие столы|открой представление задач", (WIN, 9)),
    "remove_desktop": (
        "закрой текущий рабочий стол|удали текущий рабочий стол",
        (WIN, CTRL, 115),
    ),
    "minimize": ("сверни все приложения|сверни все приложение", (WIN, 77)),
    "undo_minimize": (
        "восстанови свернутые окна|восстановить свернутые окна|восстановить свернутое окна",
        (WIN, SHIFT, 77),
    ),
    "start": ("открой меню пуск|покажи пуск", (CTRL, 27)),
    "quick": ("открой быстрые настройки|покажи быстрые настройки", (WIN, 65)),
    "notification_center": (
        "покажи центр уведомлений|открой центр уведомлений",
        (WIN, 78),
    ),
    "project": ("открой меню проецирования|выбери режим мониторов", (WIN, 80)),
    "wireless": (
        "найди беспроводной дисплей|открой трансляцию экрана|найди без проводной дисплей|найди без проводная дисплей|найди беспроводный дисплей|найди без проводный дисплей",
        (WIN, 75),
    ),
    "system_search": (
        "открой поиск виндовс|открой поиск windows|открой поиск виндоус",
        (WIN, 83),
    ),
    "quick_link": ("покажи системное меню|открой меню быстрых ссылок", (WIN, 88)),
    "tray": ("перейди к значкам трея|выдели системный трей", (WIN, 66)),
    "taskbar": ("перейди на панель задач|перейди на панели задач", (WIN, 84)),
    "screen_region": ("сделай снимок области|вырежи область экрана", (WIN, SHIFT, 83)),
    "magnifier": ("увеличь экран лупой|включи лупу", (WIN, 107)),
    "magnifier_out": ("уменьши экран лупой", (WIN, 109)),
    "magnifier_end": ("закрой лупу|выключи лупу", (WIN, 27)),
    "keyboard": (
        "переключи экранную клавиатуру|переключи экранная клавиатура",
        (WIN, CTRL, 79),
    ),
    "access": ("открой специальные возможности", (WIN, 85)),
    "gamebar": (
        "покажи игровую панель|открой игровую панель|покажи игровую панели",
        (WIN, 71),
    ),
}


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    title: str
    exe: str
    kind: str


def inspect_window(h):
    import win32gui as gui
    import win32process

    pid = win32process.GetWindowThreadProcessId(h)[1]
    path = Path(psutil.Process(pid).exe())
    exe = path.stem.lower()
    if exe == "browser" and "yandexbrowser" in str(path).lower():
        exe = "yandex"
    return Target(h, pid, gui.GetWindowText(h), exe, gui.GetClassName(h))


def visible():
    windows.windows()
    import win32gui as gui
    import pywintypes

    items = []

    def collect(h, _):
        try:
            if not gui.IsWindowVisible(h) or gui.GetWindow(h, 4):
                return
            if not gui.GetWindowText(h) or gui.GetClassName(h) in (
                "Progman",
                "WorkerW",
                "Shell_TrayWnd",
            ):
                return
            item = inspect_window(h)
            if item.pid != os.getpid():
                items.append(item)
        except (OSError, psutil.Error, pywintypes.error):
            pass

    gui.EnumWindows(collect, None)
    return items


def browser_window(w):
    return w.exe in BROWSERS.values() and (
        w.kind == "MozillaWindowClass"
        if w.exe == "firefox"
        else w.kind == "Chrome_WidgetWin_1"
    )


def browser_name(name):
    name = clean(name)
    if name in BROWSERS.values():
        return name
    return BROWSERS.get(name, BROWSERS.get(NAMES.get(name, "")))


def select(e, group, requested=""):
    candidates = visible()
    if group == "browser":
        ref = e.reference
        if requested == "там":
            if ref.window:
                candidates = [
                    w for w in candidates if (w.hwnd, w.pid, w.title) == ref.window
                ]
            elif not browser_name(ref.app):
                raise Clarify("Уточните браузер или вкладку.")
            requested = ref.app
        if requested and requested != "браузере":
            exe = browser_name(requested)
            if not exe:
                raise Clarify("В этой программе команда браузера не поддерживается.")
            candidates = [w for w in candidates if w.exe == exe]
        candidates = [w for w in candidates if browser_window(w)]
    elif group == "explorer":
        candidates = [
            w for w in candidates if w.exe == "explorer" and w.kind == "CabinetWClass"
        ]
    elif group == "switch":
        # The exact process and title will be shown in the level-2 prompt.
        # Ambiguous matches must not switch focus to an arbitrary window.
        names, _ = app_candidates(requested, e)
        stems = {EXE.get(k, k) for k in names}
        candidates = [w for w in candidates if w.exe in stems]
        if (
            2 <= len(candidates) <= 5
            and e.direct_request
            and e.origin in ("local", "voice")
        ):
            # Do not speak or log window titles. Show the full selection in
            # the local level-2 confirmation, even after a numbered answer.
            e.catalog.offer(
                candidates,
                "Найдено несколько окон, в порядке от переднего к заднему.",
                lambda w: f"{w.exe} (PID {w.pid})",
                lambda w: confirm_switch(e, w),
            )
    else:
        # Only target the actual foreground window or the one beneath AKI.
        h, _ = control.target_window()
        candidates = [w for w in candidates if w.hwnd == h]
    if not candidates:
        raise Clarify("Подходящее окно не найдено. Откройте его и повторите.")
    if len(candidates) != 1:
        raise Clarify("Найдено несколько окон. Оставьте одно окно нужной программы.")
    return candidates[0]


def confirm_switch(e, target):
    if target not in visible():
        raise Clarify("Окно изменилось. Повторите команду переключения.")
    if not e.confirm(2, f"Переключиться на окно?\n{target.exe} • {target.title[:140]}"):
        raise InterruptedError()
    return deliver(e, "switch", "switch", (), target)


def activate(target):
    import win32gui as gui

    control.focus((target.hwnd, target.title))
    if (
        gui.GetForegroundWindow() != target.hwnd
        or inspect_window(target.hwnd) != target
    ):
        raise Clarify("Фокус изменился. Действие отменено.")


def monitor(h):
    import win32api

    if len(win32api.EnumDisplayMonitors()) < 2:
        raise Clarify("Второй монитор не найден.")
    return int(win32api.MonitorFromWindow(h, 2))


def remember(e, target):
    if target is not None:
        ref = e.dialogue.set(e.origin, app=target.exe)
        ref.window = (target.hwnd, target.pid, target.title)
        if browser_window(target):
            ref.site = "browser"


def deliver(e, group, key, chord, target):
    if not target:
        if e.cancelled():
            raise InterruptedError()
        e.desktop.keys(*chord)
        return "Команда передана Windows."
    if group == "switch":
        if e.cancelled():
            raise InterruptedError()
        if target not in visible():
            raise Clarify("Окно изменилось. Повторите команду переключения.")
    old = monitor(target.hwnd) if key.startswith("monitor") else None
    activate(target)
    if e.cancelled():
        raise InterruptedError()
    if group == "switch":
        remember(e, target)
        return "Окно выбрано • " + target.exe
    if target.exe == "firefox" and key == "private":
        chord = (CTRL, SHIFT, 80)
    e.desktop.keys(*chord)
    if old is not None:
        time.sleep(0.18)
        if monitor(target.hwnd) == old:
            raise Clarify("Windows не подтвердила перенос окна.")
    if group == "browser":
        time.sleep(0.12)
        try:
            latest = inspect_window(target.hwnd)
            if latest.pid != target.pid or not browser_window(latest):
                latest = None
        except Exception:
            latest = None
        e.dialogue.set(e.origin)
        remember(e, latest)
    return "Команда передана окну • " + target.exe


def variants(text):
    return "(?:" + "|".join(map(re.escape, text.split("|"))) + ")"


def register(e, group, key, spec):
    phrases, keys = spec
    action = variants(phrases)
    example = phrases.split("|")[0]
    if group == "browser":
        action = r"(?:(?:в|во) ([\w .-]{1,36}?) |(там) )" + action
        if key in {"new_tab", "history", "downloads", "private", "new_window"}:
            alternatives = [
                name.replace("открой ", "открой там ", 1)
                for name in phrases.split("|")
                if name.startswith("открой ")
            ]
            action += "|" + variants("|".join(alternatives))
        example = "В Chrome " + example
    elif group == "explorer":
        action = "(?:в проводнике|в проводники) " + action
        example = "В Проводнике " + example
    elif group == "switch":
        action = r"(?:переключись на|перейди в окно|переключись в) (.{1,70})"

    def prepare(m):
        requested = next((v for v in m.groups() if v), "")
        if group == "browser" and not requested:
            requested = "там"
        target = None if group == "global" else select(e, group, requested)
        label = m[0] + (f"\n{target.exe} • {target.title[:140]}" if target else "")
        return label, target

    e.register(
        ("browser_" if group == "browser" else "desk_") + key,
        action,
        lambda target: deliver(e, group, key, keys, target),
        example.capitalize() if group != "browser" else example,
        3 if key in {"capture_window", "screen_region", "history_clip"} else 2,
        prepare=prepare,
    )


def install(e):
    register(e, "switch", "switch", ("Переключись на Discord", ()))
    for group, actions in (
        ("explorer", EXPLORER),
        ("browser", {**SCOPED, **BROWSER}),
        ("window", WINDOW),
        ("global", GLOBAL),
    ):
        for key, spec in actions.items():
            register(e, group, key, spec)
