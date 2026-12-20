"""Optional local diagnostics for addressed voice commands only.

Call after activation (and owner verification, when enabled). Never pass a
recognizer result, microphone buffer, dictation or a background transcript.
"""

import re
import sqlite3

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


def log_command(db: Store, text: str, state: str) -> bool:
    """Store a safe recognition attempt in the bounded, erasable event journal."""
    if not isinstance(state, str) or state not in _STATES or not isinstance(text, str):
        return False
    if not 1 <= len(text) <= 160 or not _SPEECH.fullmatch(text):
        return False
    phrase = " ".join(text.split())
    if (
        not phrase
        or SECRET.search(phrase)
        or _PRIVATE.search(phrase)
        or _NUMBER.search(phrase)
    ):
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
