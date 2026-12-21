"""File skills support the AKI documents directory and one named child folder."""

import re, shutil, os, zipfile, time, stat
from .documents import read_document

ALLOWED = {".txt", ".md", ".csv", ".png", ".jpg", ".jpeg", ".pdf", ".wav", ".docx"}


def linked(path):
    """Reject both symlinks and Windows reparse points, including on Python 3.11."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def target(root, name):
    if (
        not re.fullmatch(r"[\w ()-][\w .()-]{0,118}[\w)-]|[\w]", name)
        or ".." in name
        or re.match(r"(?i)^(con|nul|aux|prn|com\d|lpt\d)(\.|$)", name)
    ):
        raise ValueError("Недопустимое имя.")
    p = root / name
    if linked(root) or linked(p) or p.resolve().parent != root.resolve():
        raise ValueError("Ссылки запрещены.")
    if p.suffix and p.suffix.lower() not in ALLOWED:
        raise ValueError("Недопустимый тип файла.")
    return p


def import_document(root, source):
    """Copy a file chosen in the local picker. Never overwrite or launch it."""
    from pathlib import Path
    from .core import clean

    src = Path(source)
    if linked(src) or not src.is_file() or src.suffix.lower() not in ALLOWED:
        raise ValueError("Выберите обычный документ поддерживаемого типа.")
    if src.stat().st_size > 256 * 1024**2:
        raise ValueError("Размер файла превышает 256 МБ.")
    dest = target(root, clean(src.name))
    if dest.exists():
        raise ValueError("Это имя уже занято. Исходный файл оставлен без изменений.")
    created = False
    try:
        with src.open("rb") as read, dest.open("xb") as write:
            created = True
            shutil.copyfileobj(read, write, 256 * 1024)
    except Exception:
        if created:
            dest.unlink(missing_ok=True)
        raise
    return dest.name


def spoken_name(name):
    for suffix, words in (
        ("txt", "тэ икс тэ"),
        ("txt", "текст"),
        ("md", "эм дэ"),
        ("pdf", "пэ дэ эф"),
        ("pdf", "пдф"),
        ("docx", "докс"),
        ("docx", "ворд"),
        ("jpg", "джипег"),
        ("png", "пэ эн гэ"),
        ("wav", "вав"),
    ):
        if name.endswith(" точка " + words):
            return name.removesuffix(" точка " + words) + "." + suffix
    return name


def voice_read_path(text):
    """Repair only the spoken folder separator following a spelled extension."""
    name, sep, folder = text.partition(" в папки ")
    if not sep or not folder or spoken_name(name) == name:
        return text
    if " в папке " in text or " в папки " in folder:
        raise ValueError("Поддерживается один уровень папок.")
    return name + " в папке " + folder


def locate(root, text, *, document=False):
    """Resolve the spoken syntax 'имя в папке архив' without accepting a path."""
    if text.endswith(" в папке"):
        raise ValueError("Укажите имя папки.")
    name, sep, folder = text.partition(" в папке ")
    if sep:
        if " в папке " in folder:
            raise ValueError("Поддерживается один уровень папок.")
        root = target(root, folder)
        if not root.is_dir():
            raise ValueError("Папка не найдена.")
    name = spoken_name(name)
    if document:
        name = name.removesuffix(".txt") + ".txt"
    return target(root, name)


def find(root, kind, phrase, cancel):
    """Bound output and walk at most one directory below Documents, never links."""
    query, sep, folder = phrase.partition(" в папке ")
    if linked(root):
        raise ValueError("Ссылки запрещены.")
    if sep:
        directory = target(root, folder)
        if not directory.is_dir():
            raise ValueError("Папка не найдена.")
        scan = [directory]
    else:
        scan = [root]
    results = []
    for directory in scan:
        if linked(directory):
            continue
        try:
            for entry in directory.iterdir():
                if cancel.is_set():
                    raise InterruptedError()
                try:
                    target(directory, entry.name)
                    is_dir = entry.is_dir()
                    if is_dir and directory == root and kind == "файл":
                        scan.append(entry)
                    if query not in entry.name.lower().replace("ё", "е"):
                        continue
                    if kind == "папку" and is_dir and directory == root:
                        results.append(entry.name)
                    elif (
                        kind == "файл"
                        and entry.is_file()
                        and entry.suffix.lower() in ALLOWED
                    ):
                        note = "" if directory == root else " в папке " + directory.name
                        results.append(entry.name + note)
                except (OSError, ValueError):
                    continue
                if len(results) >= 50:
                    return "Первые 50 совпадений\n" + "\n".join(sorted(results))
        except (FileNotFoundError, PermissionError):
            continue
    return "\n".join(sorted(results)) or "Ничего не найдено."


def install(e):
    root = e.db.root / "Documents"
    root.mkdir(exist_ok=True)
    r = e.register

    def path(name):
        return locate(root, name)

    def create(m):
        if m[1] == "папку":
            if " в папке " in m[2]:
                raise ValueError("Поддерживается один уровень папок.")
            target(root, m[2]).mkdir()
        else:
            locate(root, m[2], document=True).touch(exist_ok=False)
        return "Создано."

    def move(m):
        src = path(m[2])
        if not src.is_file():
            raise ValueError("Файл не найден.")
        if m[1] == "перемести":
            directory = (
                root
                if m[3] == "основную папку"
                else target(root, m[3].removeprefix("папку "))
            )
            if not directory.is_dir():
                raise ValueError("Укажите папку.")
            dst = target(directory, src.name)
        elif m[1] == "переименуй" and " в папке " not in m[3]:
            dst = target(src.parent, spoken_name(m[3]))
        else:
            dst = path(m[3])
        if dst.exists() or dst.is_symlink() or dst.suffix != src.suffix:
            raise ValueError("Проверьте имя и расширение.")
        if m[1] == "скопируй":
            created = False
            try:
                with src.open("rb") as a, dst.open("xb") as b:
                    created = True
                    shutil.copyfileobj(a, b)
            except Exception:
                if created:
                    dst.unlink(missing_ok=True)
                raise
        else:
            src.rename(dst)
        return "Готово."

    def prepare_file(m):
        op, text = m[1], m[2]
        detail = m[0]
        if op == "прочитай" and e.origin == "voice":
            text = voice_read_path(text)
            name, sep, folder = text.partition(" в папке ")
            detail = f"Прочитать файл «{spoken_name(name)}»"
            if sep:
                detail += f" в папке «{folder}»"
        return detail, (op, text)

    def file(request):
        op, text = request
        p = path(text)
        if not p.is_file():
            raise ValueError("Файл не найден.")
        if op == "открой":
            if p.suffix not in ALLOWED:
                raise ValueError("Нужен документ.")
            os.startfile(p)
            return "Документ открыт."
        if op == "архивируй":
            with zipfile.ZipFile(
                p.with_name(p.name + ".zip"), "x", zipfile.ZIP_DEFLATED
            ) as z:
                z.write(p, p.name)
            return "Архив создан."
        text = read_document(p, e.cancel)
        return text[:2000] if op == "прочитай" else e.ai.summarize(text)

    def trash(m):
        from send2trash import send2trash

        p = path(m[1])
        if not p.is_file():
            raise ValueError("Файл не найден.")
        send2trash(str(p))
        return "Файл в корзине."

    def shot(m):
        p = target(root, f"экран-{time.time_ns()}.png")
        with e.capture_screen() as frame:
            frame.save(p)
        return "Сохранено • " + p.name

    r(
        "findfile",
        r"найди (файл|папку) (.+)",
        lambda m: find(root, m[1], m[2], e.cancel),
        "Найди файл отчёт",
        remote=False,
    )
    r(
        "create",
        r"создай (папку|документ|текстовый документ) (.+)",
        create,
        "Создай документ отчёт",
        2,
    )
    r(
        "move",
        # An incomplete screenshot request must never become a file copy.
        # Explicit «скопируй файл экран ...» remains a normal file operation.
        r"(?!скопируй (?:снимок )?экрана? в буфер)"
        r"(скопируй|переименуй|перемести) (?:файл )?(.+?) (?:в (?!папке )|как )(.+)",
        move,
        "Переименуй файл план.txt в итог.txt",
        2,
    )
    r(
        "document",
        r"(открой|прочитай|архивируй|проанализируй) (?:документ|файл) (.+)",
        file,
        "Прочитай файл план.txt",
        3,
        prepare=prepare_file,
    )
    r(
        "trash",
        r"(?:удали файл|в корзину|перемести в корзину) (.+)",
        trash,
        "Удали файл план.txt",
        3,
    )
    r(
        "screenshot",
        r"(?:сделай |создай )?(?:скриншот|снимок экрана)",
        shot,
        "Сделай скриншот",
        3,
    )
