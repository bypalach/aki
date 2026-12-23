"""Explicit local, whole-command app corrections. Never learned from ASR output."""

import json
import re

from ..core import clean
from ..storage import SECRET

_KEY = "voice_app_corrections"
_OPEN = re.compile(r"(открой|запусти) ([a-zа-я0-9]+(?:[ -][a-zа-я0-9]+){0,5})")
_REJECT = re.compile(
    r"\b(?:не|нет|нельзя|отмена|отмени|стоп|и|или|потом|затем|открой|запусти|"
    r"закрой|выключи|удали|найди|cmd|powershell|pwsh|wscript|mshta|rundll32)\b"
)
_JOINED = re.compile(
    r"аки\s*(?:(открой|запусти)\s*(дискорд|discord|браузер|стим|телеграм|ютуб)|"
    r"(который)\s*(час)|(включи)\s*(музыку))[.!?]*",
    re.I,
)


def split_wake(text: str) -> str:
    """Restore only lost spaces in a closed set. Never prefix an inferred name."""
    if match := _JOINED.fullmatch(text.strip()):
        restored = "аки " + " ".join(part.lower() for part in match.groups() if part)
        if restored != clean(text):
            return restored
    return text


def _pair(heard, intended):
    if any(
        type(v) is not str or len(v) > 100 or SECRET.search(v)
        for v in (heard, intended)
    ):
        raise ValueError("Проверьте длину и отсутствие секретов.")
    a, b = clean(heard), clean(intended)
    src, dest = _OPEN.fullmatch(a), _OPEN.fullmatch(b)
    if (
        not src
        or not dest
        or src[1] != dest[1]
        or a == b
        or _REJECT.search(src[2])
        or _REJECT.search(dest[2])
    ):
        raise ValueError(
            "Укажите две разные команды с одинаковым глаголом «открой» или «запусти» и названием программы."
        )
    return a, b


def history(db) -> dict[str, list[str]]:
    """Keep up to ten explicitly saved revisions per active rule."""
    data = db.get(_KEY, {})
    if type(data) is not dict or len(data) > 250:
        raise ValueError("Повреждён словарь. Проверьте настройки.")
    for key, values in data.items():
        if not isinstance(values, list) or not 1 <= len(values) <= 10:
            raise ValueError("Повреждена история исправлений.")
        for value in values:
            if _pair(key, value) != (key, value):
                raise ValueError("Проверьте словарь исправлений.")
    return data


def entries(db) -> dict[str, str]:
    return {key: values[-1] for key, values in history(db).items()}


def _merge(db, pairs, replace=False):
    with db.lock:
        data = history(db)
        for item in pairs:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise ValueError("В каждой строке нужны две команды.")
            key, value = _pair(*item)
            if key in data and data[key][-1] != value and not replace:
                raise ValueError("Для этой фразы уже есть другое исправление.")
            if key not in data or data[key][-1] != value:
                data[key] = [*data.get(key, [])[-9:], value]
        if data.keys() & {v[-1] for v in data.values()}:
            raise ValueError("Нельзя соединять несколько исправлений в цепочку.")
        if len(data) > 250:
            raise ValueError("В словаре может быть до 250 записей.")
        db.set(_KEY, data)


def save(db, heard, intended, *, replace=False):
    _merge(db, [(heard, intended)], replace)


def remove(db, heard):
    with db.lock:
        data = history(db)
        data.pop(clean(heard), None)
        db.set(_KEY, data)


def reset(db):
    db.set(_KEY, {})


def export_json(db):
    return json.dumps(list(entries(db).items()), indent=2, ensure_ascii=False)


def import_json(db, text):
    if not isinstance(text, str) or len(text) > 100_000:
        raise ValueError("Проверьте размер словаря.")
    try:
        pairs = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Проверьте формат JSON.") from exc
    if not isinstance(pairs, list) or len(pairs) > 250:
        raise ValueError("Ожидается список до 250 пар команд.")
    _merge(db, pairs)


def resolve(db, text):
    """Validate again at point of use, even if settings were manually edited."""
    key = clean(text)
    data = db.get(_KEY, {})
    if not isinstance(data, dict) or len(data) > 250:
        raise ValueError("Проверьте словарь исправлений.")
    if key not in data:
        return None
    choices = data[key]
    if not isinstance(choices, list) or not 1 <= len(choices) <= 10:
        raise ValueError("Проверьте историю исправлений.")
    return _pair(key, choices[-1])[1]
