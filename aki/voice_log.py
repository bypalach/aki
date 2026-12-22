"""Optional local diagnostics for addressed voice commands only.

Call after activation (and owner verification, when enabled). Never pass a
recognizer result, microphone buffer, dictation or a background transcript.
"""

import re
import sqlite3
from datetime import datetime

from .basic import NUM
from .storage import SECRET, Store

_STATES = {
    "command": "команда",
    "manual": "ручной ввод",
    "wake": "имя",
    "unknown": "уточнение",
    "confidence": "речь неразборчива",
}

# A command is a short, single line of ordinary speech. Reject URLs, paths,
# e-mail addresses, digits and control characters, including bidi overrides.
_SPEECH = re.compile(r"[А-Яа-яЁёA-Za-z ,?!«»–—-]+[.!?]?")
# Check the entire string, including later clauses, before displaying anything.
# The event table deliberately does not apply Store's normal secret check.
_PRIVATE = re.compile(
    r"\b(?:запиш|запис|запом|напом|заметк|задач[ау]\b|отправ|пошли\b|письм|сообщени|"
    r"напечат|печат|введи|дикт|надикт|прочит|прочт|текст|буфер|скопир|встав|"
    r"найди|поищи|загугли|ищи\b|поиск|таймер|будильник|файл|документ|"
    r"создай|переимен|перемест|изображени|переведи|перевод|"
    r"адрес|телефон|почт|паспорт|снилс|личные данные|дата рождения|логин|код\b|пин\b|ключ\b|кошел[ье]|"
    r"ток[еи]н|парол|сид фраз|банк|номер карт|"
    r"token|secret|password|pin\b|email|https?|www\b|login|passphrase)",
    re.IGNORECASE,
)
_NUMBER = re.compile(
    r"\b(?:" + "|".join(NUM) + r"|нуль|двести|триста|четыреста|\w+сот|тысяч\w*)\b",
    re.IGNORECASE,
)


def _safe_phrase(text):
    if not 1 <= len(text) <= 160 or not _SPEECH.fullmatch(text):
        return ""
    phrase = " ".join(text.split())
    if (
        not phrase
        or SECRET.search(phrase)
        or _PRIVATE.search(phrase)
        or _NUMBER.search(phrase)
    ):
        return ""
    return phrase


def phrase_rows(db: Store):
    """Only offer filtered, opt-in speech entries. Never export arbitrary event bodies."""
    rows = {}
    for key, body, _, stamp in db.rows("event"):
        if not isinstance(body, str) or not body.startswith("Речь · "):
            continue
        parts = body.split(" · ", 2)
        if len(parts) != 3 or parts[1] not in _STATES.values():
            continue
        quoted = parts[2]
        if not quoted.startswith("«") or not quoted.endswith("»"):
            continue
        phrase = _safe_phrase(quoted[1:-1])
        if not phrase:
            continue
        try:
            date = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        rows[key] = f"{date}   Речь · {parts[1]} · «{phrase}»"
    return rows


def log_command(db: Store, text: str, state: str) -> bool:
    """Store a safe recognition attempt in the bounded, erasable event journal."""
    if not isinstance(state, str) or state not in _STATES or not isinstance(text, str):
        return False
    phrase = _safe_phrase(text)
    if not phrase:
        return False
    try:
        # Make the opt-in check and the append atomic against toggling it off.
        with db.lock:
            if db.get("voice_log", False) is not True:
                return False
            db.add("event", f"Речь · {_STATES[state]} · «{phrase}»")
    except (sqlite3.Error, OSError, ValueError):
        # A closed or read-only journal must never prevent a voice command.
        return False
    return True
