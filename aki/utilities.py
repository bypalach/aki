"""Read-only PC metrics, bounded document queries and local clipboard operations."""

from datetime import datetime
import io
import platform
import re
import time

import psutil

from . import files, windows
from .core import Clarify
from .storage import SECRET


def duration(seconds):
    minutes = int(max(0, seconds)) // 60
    return f"{minutes // 60} ч {minutes % 60} мин"


def battery(remaining=False):
    b = psutil.sensors_battery()
    if b is None:
        raise Clarify("Windows не нашла аккумулятор.")
    if remaining:
        if b.power_plugged:
            return "Подключено питание от сети."
        if b.secsleft is None or b.secsleft < 0:
            raise Clarify("Пока нет оценки оставшегося времени.")
        return "На батарее осталось примерно " + duration(b.secsleft)
    return f"Заряд {b.percent:.0f}%. " + (
        "От сети." if b.power_plugged else "От батареи."
    )


def cpu_frequency():
    f = psutil.cpu_freq()
    if not f or not f.current:
        raise Clarify("Частота недоступна.")
    return f"Текущая частота ЦП по данным ОС • {f.current:.0f} МГц."


def traffic(network):
    io = psutil.net_io_counters() if network else psutil.disk_io_counters()
    if io is None:
        raise Clarify("Счётчики недоступны.")
    if network:
        return f"Счётчик сети • получено {io.bytes_recv // 2**20} МБ, отправлено {io.bytes_sent // 2**20} МБ."
    return f"Счётчик дисков • прочитано {io.read_bytes // 2**20} МБ, записано {io.write_bytes // 2**20} МБ."


def enabled_interfaces():
    rows = [
        name
        for name, info in psutil.net_if_stats().items()
        if info.isup and not SECRET.search(name)
    ]
    return (
        "Активные интерфейсы • " + ", ".join(rows[:12])
        if rows
        else "Нет активных интерфейсов."
    )


def displays():
    windows.windows()
    import win32api

    rows = []
    for i, (handle, _, _) in enumerate(win32api.EnumDisplayMonitors(), 1):
        info = win32api.GetMonitorInfo(handle)
        x, y, x2, y2 = info["Monitor"]
        rows.append(
            f"{i}. {x2 - x} × {y2 - y}" + (" • основной" if info["Flags"] & 1 else "")
        )
    return "\n".join(rows) or "Мониторы недоступны."


METRICS = {
    "uptime": (
        "сколько работает компьютер|время работы компьютера|сколько работает компьютера|как долго работает компьютер",
        lambda: "С загрузки ОС прошло " + duration(time.time() - psutil.boot_time()),
    ),
    "battery": ("какой заряд батареи|заряд ноутбука", battery),
    "remaining": (
        "на сколько хватит батареи|сколько осталось работать от батареи|насколько хватит батареи",
        lambda: battery(True),
    ),
    "version": (
        "какая версия виндовс|какая версия windows|какая сборка виндовс|какая версия виндоус",
        lambda: platform.system() + " " + platform.version(),
    ),
    "cores": (
        "сколько ядер у процессора|сколько потоков у процессора",
        lambda: (
            f"Ядра • {psutil.cpu_count(logical=False) or 'нет данных'}. Потоки • {psutil.cpu_count() or 'нет данных'}."
        ),
    ),
    "frequency": ("частота процессора|какая частота процессора", cpu_frequency),
    "network": ("сколько трафика израсходовано|сетевой трафик", lambda: traffic(True)),
    "disk_io": (
        "сколько данных записано на диск|статистика записи на диск|сколько данных записана на диск",
        lambda: traffic(False),
    ),
    "interfaces": (
        "покажи активные сетевые адаптеры|какие сетевые интерфейсы активны|покажи активное сетевые адаптеры",
        enabled_interfaces,
    ),
    "displays": (
        "покажи подключенные мониторы|разрешение мониторов|покажи подключенные монитора|покажи список мониторов",
        displays,
    ),
    "process_count": (
        "сколько процессов запущено|число процессов|сколько процессов запущены|сколько запущено процессов",
        lambda: f"Процессов • {len(psutil.pids())}.",
    ),
}


def text_stats(value):
    return f"Слов • {len(value.split())}. Символов • {len(value)}. Строк • {len(value.splitlines())}."


CLIP = {
    "stats": "сколько слов в буфере|сколько слов буфере|сколько слов в буфере обмена|посчитай символы в буфере",
    "upper": "переведи буфер в верхний регистр|переведи буфер в верхние регистры|переведи буфер в верхнем регистре|переведи буфер верхнем регистре|сделай текст в буфере заглавным",
    "lower": "переведи буфер в нижний регистр|переведи буфер в нижний регистры|переведи буфер в нижнем регистре|переведи буфер нижнем регистре",
    "sort": "отсортируй строки в буфере|отсортируй буфер по алфавиту",
    "unique": "удали дубликаты строк в буфере|удали дубликата строк в буфере|убери повторы строк в буфере",
    "empty": "удали пустые строки в буфере|убери пустые строки в буфере",
    "spaces": "убери лишние пробелы в буфере|убери лишней пробелов буфере",
    "join": "объедини строки в буфере|сделай буфер одной строкой|объединить строки в буфере",
}


def transform(key, text):
    if len(text) > 100_000 or SECRET.search(text):
        raise Clarify("Возможные секреты или слишком много текста. Буфер не изменён.")
    lines = text.splitlines()
    actions = {
        "stats": lambda: text_stats(text),
        "upper": text.upper,
        "lower": text.lower,
        "sort": lambda: "\r\n".join(sorted(lines, key=str.casefold)),
        "unique": lambda: "\r\n".join(dict.fromkeys(lines)),
        "empty": lambda: "\r\n".join(line for line in lines if line.strip()),
        "spaces": lambda: re.sub(r"[ \t]+", " ", text),
        "join": lambda: " ".join(lines),
    }
    return actions[key]()


def change_clip(key):
    windows.windows()
    import win32clipboard as cb

    cb.OpenClipboard()
    try:
        if not cb.IsClipboardFormatAvailable(13):
            raise Clarify("Нужен текст в буфере обмена.")
        before = cb.GetClipboardData(13)
        result = transform(key, before)
        if key == "stats":
            return result
        if not result or result == before:
            return "Текст в буфере не изменён."
        cb.EmptyClipboard()
        try:
            cb.SetClipboardText(result, 13)
        except Exception:
            cb.SetClipboardText(before, 13)
            raise
        return "Текст в буфере обновлён."
    finally:
        cb.CloseClipboard()


def capture(e):
    windows.windows()
    import win32clipboard as cb

    with e.capture_screen() as frame, io.BytesIO() as stream:
        frame.convert("RGB").save(stream, "BMP")
        dib = stream.getvalue()[14:]
    if e.cancelled():
        raise InterruptedError()
    cb.OpenClipboard()
    try:
        cb.EmptyClipboard()
        cb.SetClipboardData(8, dib)
    finally:
        cb.CloseClipboard()
    return "Снимок экрана в буфере."


LISTS = {
    "latest": "покажи свежие документы аки|последние файлы аки",
    "largest": "покажи самые большие файлы аки|крупные документы аки",
    "folders": "покажи папки аки|список папок аки",
    "totals": "сколько места занимают документы аки|сколько места занимает документы аки|размер папки документов аки",
}


def listing(key, root, e):
    if files.linked(root):
        raise Clarify("Папка недоступна.")
    selected = []
    for index, p in enumerate(root.iterdir()):
        if e.cancelled():
            raise InterruptedError()
        if index >= 5000:
            raise Clarify("В папке больше 5000 элементов. Уточните запрос.")
        if files.linked(p) or SECRET.search(p.name):
            continue
        if key == "folders":
            if p.is_dir():
                selected.append(p.name)
        elif p.is_file() and p.suffix.lower() in files.ALLOWED:
            stat = p.stat()
            selected.append((stat.st_mtime, stat.st_size, p.name))
    if key == "folders":
        return "\n".join(sorted(selected)[:20]) or "Нет вложенных папок."
    if key == "totals":
        return f"В корне документов AKI • {len(selected)} файлов, {sum(x[1] for x in selected)} байт."
    selected.sort(key=lambda x: x[0 if key == "latest" else 1], reverse=True)
    return (
        "\n".join(
            f"{name} • {size} Б • {datetime.fromtimestamp(stamp):%d.%m.%Y %H:%M}"
            for stamp, size, name in selected[:10]
        )
        or "Документов нет."
    )


def metadata(root, name, words):
    p = files.locate(root, name)
    if not p.is_file() or p.suffix.lower() not in files.ALLOWED:
        raise Clarify("Документ не найден.")
    info = p.stat()
    if words:
        if (
            p.suffix.lower() not in {".txt", ".csv", ".md"}
            or info.st_size > 1024 * 1024
        ):
            raise Clarify("Нужен текстовый документ UTF-8 размером до 1 МБ.")
        try:
            return text_stats(p.read_text(encoding="utf-8-sig"))
        except UnicodeError:
            raise Clarify("Нужна кодировка UTF-8.") from None
    return f"{info.st_size} байт. Изменён {datetime.fromtimestamp(info.st_mtime):%d.%m.%Y %H:%M}."


def install(e):
    for key, (aliases, fn) in METRICS.items():
        e.register(
            "pc_" + key,
            aliases,
            lambda m, f=fn: f(),
            aliases.split("|")[0].capitalize(),
            remote=False,
        )
    for key, aliases in CLIP.items():
        e.register(
            "clipboard_" + key,
            aliases,
            lambda m, k=key: change_clip(k),
            aliases.split("|")[0].capitalize(),
            3,
        )
    e.register(
        "capture_clip",
        "скопируй экран в буфер|скопируй экран в буфера|скопируй экран в буфер обмена|снимок экрана в буфер|снимок экрана в буфер обмена|сделай снимок экрана в буфер",
        lambda m: capture(e),
        "Скопируй экран в буфер",
        3,
    )
    root = e.db.root / "Documents"
    for key, aliases in LISTS.items():
        e.register(
            "files_" + key,
            aliases,
            lambda m, k=key: listing(k, root, e),
            aliases.split("|")[0].capitalize(),
            2,
        )
    e.register(
        "file_info",
        r"(?:покажи свойства файла|размер файла|когда изменен файл) (.+)",
        lambda m: metadata(root, m[1], False),
        "Размер файла план.txt",
        2,
    )
    e.register(
        "file_words",
        r"(?:сколько слов (?:в )?файле|посчитай слова в файле) (.+)",
        lambda m: metadata(root, m[1], True),
        "Сколько слов в файле план.txt",
        3,
    )
