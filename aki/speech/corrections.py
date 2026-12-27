"""Separate local rules for application commands and selected draft text. Never learned from ASR output."""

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
    re.IGNORECASE,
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


_TERM = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]+(?:[ -][a-zA-Zа-яА-ЯёЁ0-9]+){0,7}")


def _draft_pair(heard, intended):
    """No command syntax, addresses, hidden characters or multi-line replacements."""
    for item in (heard, intended):
        if (
            type(item) is not str
            or len(item) > 80
            or not _TERM.fullmatch(item.strip(" "))
            or SECRET.search(item)
            or _REJECT.search(clean(item))
        ):
            raise ValueError(
                "Укажите имя или сокращение без адресов, команд и специальных символов."
            )
    key, value = clean(heard), intended.strip(" ")
    if key == value:
        raise ValueError("Укажите отличающееся написание.")
    return key, value


class RuleBook:
    """A validated, local collection with bounded history and atomic import."""

    def __init__(self, key, validate):
        self.key = key
        self.validate = validate

    def history(self, db) -> dict[str, list[str]]:
        """Keep up to ten explicitly saved revisions per active rule."""
        data = db.get(self.key, {})
        if type(data) is not dict or len(data) > 250:
            raise ValueError("Повреждён словарь. Проверьте настройки.")
        for key, values in data.items():
            if not isinstance(values, list) or not 1 <= len(values) <= 10:
                raise ValueError("Повреждена история исправлений.")
            for value in values:
                if self.validate(key, value) != (key, value):
                    raise ValueError("Проверьте словарь исправлений.")
        return data

    def entries(self, db) -> dict[str, str]:
        return {key: values[-1] for key, values in self.history(db).items()}

    def _merge(self, db, pairs, replace=False):
        with db.lock:
            data = self.history(db)
            for item in pairs:
                if not isinstance(item, (tuple, list)) or len(item) != 2:
                    raise ValueError("В каждой строке нужны два текста.")
                key, value = self.validate(*item)
                if key in data and data[key][-1] != value and not replace:
                    raise ValueError("Для этой фразы уже есть другое исправление.")
                if key not in data or data[key][-1] != value:
                    data[key] = [*data.get(key, [])[-9:], value]
            if any(clean(v[-1]) in data and clean(v[-1]) != k for k, v in data.items()):
                raise ValueError("Нельзя соединять несколько исправлений в цепочку.")
            if len(data) > 250:
                raise ValueError("В словаре может быть до 250 записей.")
            db.set(self.key, data)

    def save(self, db, heard, intended, *, replace=False):
        self._merge(db, [(heard, intended)], replace)

    def remove(self, db, heard):
        with db.lock:
            data = self.history(db)
            data.pop(clean(heard), None)
            db.set(self.key, data)

    def reset(self, db):
        db.set(self.key, {})

    def export_json(self, db):
        pairs = list(self.entries(db).items())
        # Retain the original app format. Never import a draft as a command.
        payload = pairs if self.key == _KEY else {self.key: pairs}
        return json.dumps(payload, indent=2, ensure_ascii=False)

    def import_json(self, db, text):
        if not isinstance(text, str) or len(text) > 100_000:
            raise ValueError("Проверьте размер словаря.")
        try:
            pairs = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise ValueError("Проверьте формат JSON.") from exc
        if self.key != _KEY:
            if not isinstance(pairs, dict) or set(pairs) != {self.key}:
                raise ValueError("Выберите JSON со словарём черновиков.")
            pairs = pairs[self.key]
        if not isinstance(pairs, list) or len(pairs) > 250:
            raise ValueError("Ожидается список до 250 пар.")
        self._merge(db, pairs)

    def resolve(self, db, text):
        """Validate again at point of use, even if settings were manually edited."""
        key = clean(text)
        data = db.get(self.key, {})
        if not isinstance(data, dict) or len(data) > 250:
            raise ValueError("Проверьте словарь исправлений.")
        if key not in data:
            return None
        choices = data[key]
        if not isinstance(choices, list) or not 1 <= len(choices) <= 10:
            raise ValueError("Проверьте историю исправлений.")
        return self.validate(key, choices[-1])[1]


commands = RuleBook(_KEY, _pair)
drafts = RuleBook("voice_draft_terms_v1", _draft_pair)

# Keep all existing call sites scoped to whole application commands.
history = commands.history
entries = commands.entries
save = commands.save
remove = commands.remove
reset = commands.reset
export_json = commands.export_json
import_json = commands.import_json
resolve = commands.resolve
