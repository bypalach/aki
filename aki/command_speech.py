"""Optional offline second reading of an already addressed desktop command.

The result of this module is a *proposal*, never permission to run a command.
No ASR output can supply its own confidence score, wake word or identity here.
"""

import re
from dataclasses import dataclass

from .basic import NUM, SITES
from .catalog import NAMES, PRODUCTS, VOICE_HINTS, names_for
from .core import WAKE, activate, clean
from .russian import words
from .storage import SECRET
from .windows import APPS

# Limit reconsideration to short single commands. Never re-interpret an open
# payload (search, dictation, file operation etc.) or discard a negation.
_WORDS = re.compile(r"[a-zа-яё0-9 ,?!.-]{1,112}", re.I)
_STOP = re.compile(
    r"\b(?:не|нет|нельзя|отмена|отмени|стоп|без|потом|затем|вместо|"
    r"выключи компьютер|удали|сотри|закрой|перезапусти|перезагрузи|прочитай|покажи текст|найди|поищи|загугли|напиши|запиши|напечатай|диктуй|скажи текст|"
    r"запомни|отправь|файл\w*|документ\w*|сообщени\w*|парол\w*)\b",
    re.I,
)
_FIXED = {
    "time",
    "date",
    "status",
    "timer_status",
    "media",
    "media_key",
    "media_title",
    "keys",
    "sound",
    "volume",
    "calendar",
    "hello",
}
_PREFIX = ("place_", "pc_", "browser_", "desk_", "player_", "audio_")
_APP = ("app", "desk_switch")
_KNOWN = (
    set(APPS)
    | set(SITES)
    | set(NAMES)
    | set(NAMES.values())
    | set(PRODUCTS)
    | {name for group in PRODUCTS.values() for name in group}
    | {"браузер"}
)


@dataclass(frozen=True)
class Proposal:
    command: str
    skill: str


def plain(text):
    return bool(
        _WORDS.fullmatch(text)
        and not _STOP.search(text)
        and not SECRET.search(text)
        and not re.search(r"[.!?].*\w|\bи\b", text, re.I)
    )


def _single(engine, command):
    parts = engine.split_sequence(command, "voice")
    if len(parts) != 1:
        return "sequence", None
    skill, match = engine.match(parts[0])
    return (skill.name if skill else ""), match


def _known(engine, name):
    if (
        name in _KNOWN
        or name in engine.db.get("apps", {})
        or name in engine.db.get("sites", {})
    ):
        return True
    # Consult only the current snapshot. Never scan Windows on the audio thread.
    keys = names_for(name)
    return any(clean(app.label) in keys for app in engine.catalog.items or ())


def _numbers(command):
    tokens = re.findall(r"[а-я]+|[0-9]+", clean(command))
    # Compare the spoken values, including «сорок два» versus «42».
    return [
        word
        for token in tokens
        if token in NUM or token.isdigit()
        for word in (
            words(int(token)) if token.isdigit() and len(token) <= 3 else token
        ).split()
    ]


def _allowed(engine, name):
    if not (name in _FIXED or name.startswith(_PREFIX)):
        return False
    return engine.skills[name].level < 3


def still_matches(engine, proposal):
    return _single(engine, proposal.command)[0] == proposal.skill


def review(engine, original, *, uncertain, named, read, step):
    """Call the expensive decoder only on misses, low confidence or ambiguous apps.

    Caller must first enforce owner verification and first-pass activation.
    No chat, catalog refresh, action execution or change to conversation state.
    """
    if not plain(original):
        return None
    first, match = _single(engine, original)
    targets = set()
    if first in _APP:
        name = match[1]
        if _known(engine, name):
            if not uncertain:
                return None
            targets = names_for(name)
        elif name in VOICE_HINTS:
            targets = {VOICE_HINTS[name]}
    elif first and (not uncertain or not _allowed(engine, first)):
        return None

    step("GIGA_CHECK")
    try:
        text = read()
    except InterruptedError:
        raise
    except Exception:
        # Model errors must not break Vosk or leak native error text to logs.
        step("GIGA_FAIL")
        return None
    if not text or (named and not WAKE.match(text)):
        return None
    candidate = activate(text, True).strip(" ,.!?")
    if (
        WAKE.match(candidate)
        or not plain(candidate)
        or _numbers(original) != _numbers(candidate)
    ):
        return None
    second, match = _single(engine, candidate)
    # Agreement on "open" or "switch" is insufficient if a known target
    # changed. A voice hint limits possible suggestions, never execution.
    if targets and (second != first or targets.isdisjoint(names_for(match[1]))):
        return None
    if second in _APP:
        if first != second or not _known(engine, match[1]):
            return None
    elif not _allowed(engine, second):
        return None
    if first and first != second and first != "app":
        return None
    if first == "app" and not (
        second == "app" or second.startswith(("place_", "desk_"))
    ):
        return None
    if clean(original) == clean(candidate):
        step("GIGA_MATCH")
        if not uncertain:
            return None
    return Proposal(candidate, second)
