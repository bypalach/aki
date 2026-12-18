"""File skills only operate on simple names within the AKI documents directory."""

import re, shutil, os, zipfile, time
from .storage import SECRET

ALLOWED = {".txt", ".md", ".csv", ".png", ".jpg", ".jpeg", ".pdf", ".wav"}


def target(root, name):
    if (
        not re.fullmatch(r"[\w ()-][\w .()-]{0,118}[\w)-]|[\w]", name)
        or ".." in name
        or re.match(r"(?i)^(con|nul|aux|prn|com\d|lpt\d)(\.|$)", name)
    ):
        raise ValueError("Недопустимое имя.")
    p = root / name
    if (
        p.is_symlink()
        or p.resolve().parent != root.resolve()
        or getattr(os.path, "isjunction", lambda _: False)(p)
    ):
        raise ValueError("Ссылки запрещены.")
    if p.suffix and p.suffix.lower() not in ALLOWED:
        raise ValueError("Недопустимый тип файла.")
    return p


def import_document(root, source):
    """Copy a file chosen in the local picker. Never overwrite or launch it."""
    from pathlib import Path
    from .core import clean

    src = Path(source)
    if src.is_symlink() or not src.is_file() or src.suffix.lower() not in ALLOWED:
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
        ("jpg", "джипег"),
        ("png", "пэ эн гэ"),
        ("wav", "вав"),
    ):
        if name.endswith(" точка " + words):
            return name.removesuffix(" точка " + words) + "." + suffix
    return name


def install(e):
    root = e.db.root / "Documents"
    root.mkdir(exist_ok=True)
    r = e.register

    def path(name):
        return target(root, spoken_name(name))

    def create(m):
        if m[1] == "папку":
            path(m[2]).mkdir()
        else:
            path(m[2].removesuffix(".txt") + ".txt").touch(exist_ok=False)
        return "Создано."

    def move(m):
        src = path(m[2])
        dst = path(m[3])
        if not src.is_file():
            raise ValueError("Файл не найден.")
        if m[1] == "перемести":
            if not dst.is_dir():
                raise ValueError("Укажите папку.")
            dst = dst / src.name
        if dst.exists() or dst.is_symlink() or dst.suffix != src.suffix:
            raise ValueError("Проверьте имя и расширение.")
        if m[1] == "скопируй":
            with src.open("rb") as a, dst.open("xb") as b:
                shutil.copyfileobj(a, b)
        else:
            src.rename(dst)
        return "Готово."

    def file(m):
        op = m[1]
        p = path(m[2])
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
        if p.suffix not in (".txt", ".md", ".csv") or p.stat().st_size > 128000:
            raise ValueError("Нужен текст UTF-8 до 128 КБ.")
        text = p.read_text(encoding="utf-8-sig")
        if SECRET.search(text):
            raise ValueError("В документе возможны секреты.")
        return text[:2000] if op == "прочитай" else e.ai.summarize(text)

    def trash(m):
        from send2trash import send2trash

        p = path(m[1])
        if not p.is_file():
            raise ValueError("Файл не найден.")
        send2trash(str(p))
        return "Файл в корзине."

    def shot(m):
        p = root / f"экран-{time.time_ns()}.png"
        with e.capture_screen() as frame:
            frame.save(p)
        return "Сохранено • " + p.name

    r(
        "findfile",
        r"найди (?:файл|папку) (.+)",
        lambda m: (
            ", ".join(p.name for p in root.iterdir() if m[1] in p.name.lower())
            or "Ничего не найдено."
        ),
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
        r"(скопируй|переименуй|перемести) (?:файл )?(.+?) (?:в|как) (.+)",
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
