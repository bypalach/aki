"""Short, source-scoped references. No persistence, transcript or LLM."""

from dataclasses import dataclass
import re
import time

PREFIX = re.compile(
    r"^(?:(?:а теперь|теперь|ну|короче|м{2,}|пожалуйста|давай)"
    r"|(?P<modal>(?:ты )?с?можешь(?: ли ты)?|можно))[, ]+",
    re.I,
)
OPENING = re.compile(
    r"^(открой|покажи|запусти|зайди|перейди|переключись|скажи|подскажи|"
    r"включи|сделай|поставь|установи|сверни|разверни)(?:[- ]ка)?[, ]+",
    re.I,
)
PAUSE = re.compile(r"^(?:мне|пожалуйста|м{2,}|ну|короче)[, ]+", re.I)
# Only following a direct request («можешь открыть»). Do not rewrite arbitrary
# words in a title or turn infinitives in a negative statement into commands.
INFINITIVES = {
    "открыть": "открой",
    "запустить": "запусти",
    "показать": "покажи",
    "зайти": "зайди",
    "перейти": "перейди",
    "переключиться": "переключись",
    "переключить": "переключи",
    "сказать": "скажи",
    "подсказать": "подскажи",
    "включить": "включи",
    "сделать": "сделай",
    "поставить": "поставь",
    "установить": "установи",
    "свернуть": "сверни",
    "развернуть": "разверни",
}
# Also protect a payload at the end of a sequence, before it has been split.
DATA = re.compile(
    r"\b(?:найди|поищи|загугли|ищи|напечатай|введи текст|запиши|скопируй в буфер|"
    r"запомни|прочитай|отправь|пошли|добавь|напомни|канал|канала|канале) ",
    re.I,
)


def spoken_request(text):
    """Remove discourse markers only before an imperative or its opening target."""
    text = " ".join(text.split())
    rest = text
    modal = False
    while m := PREFIX.match(rest):
        modal = modal or bool(m["modal"])
        rest = rest[m.end() :]
    if not rest:
        return text
    if modal:
        while gap := PAUSE.match(rest):
            rest = rest[gap.end() :]
        if verb := re.match(r"^([а-яё]+)[, ]+", rest, re.I):
            imperative = INFINITIVES.get(verb[1].lower())
            if imperative:
                rest = imperative + " " + rest[verb.end() :]
    rest = re.sub(
        r"^переключи(?:[- ]ка)?[, ]+(?:пожалуйста[, ]+)?меня(?=[, ]+(?:на|в) )",
        "переключись",
        rest,
        flags=re.I,
    )
    if m := OPENING.match(rest):
        tail = rest[m.end() :]
        while gap := PAUSE.match(tail):
            tail = tail[gap.end() :]
        rest = m[1] + " " + tail
    if not DATA.search(rest):
        rest = re.sub(r"[, ]+пожалуйста[.!?]*$", "", rest, flags=re.I)
    return rest


# Vosk sometimes joins «ролик с» into one word and confuses case endings.
# Restrict repairs to the object of a dated-video request, before a name.
_VIDEO_HEADER = re.compile(
    r"^((?:на этом канале )?(?:покажи|открой|включи|запусти) (?:там |на этом канале )?)"
    r"(последн(?:ий|ие|ее|яя)|предыдущ(?:ий|ие|ее|ей)) "
    r"(ролекс(?= канала .)|(?:ролика?|видео|видя)(?=$| (?:с канала |на канале |от канала |на этом канале$|там$)))",
    re.IGNORECASE,
)


# Full, single voice commands only. Do not substitute inside a search,
# a channel title, an app argument, a note or an explicit negation.
_VOICE_MENUS = {
    "открой панель эмоции": "открой панель эмодзи",
    "открой панелью эмоции": "открой панель эмодзи",
    "открой быстро и настройки": "открой быстрые настройки",
}


def voice_part(text):
    """Normalize a complete spoken step after the engine identifies its scope."""
    return _VOICE_MENUS.get(text.lower().strip(" ,.!?")) or voice_video_request(text)


def voice_video_request(text):
    """Repair a speech-only command prefix. Never correct search, dictation or a title."""
    match = _VIDEO_HEADER.match(text)
    if not match:
        return text
    verb, order, noun = match.groups()
    previous = order.lower().startswith("пред")
    if noun.lower().startswith("вид"):
        words = "предыдущее видео" if previous else "последнее видео"
    else:
        words = "предыдущий ролик" if previous else "последний ролик"
        if noun.lower() == "ролекс":
            words += " с"
    return verb + words + text[match.end() :]


@dataclass
class Reference:
    site: str = ""
    app: str = ""
    channel: str = ""
    selection: object = None
    video: str = ""
    window: tuple = ()
    expires: float = 0

    def touch(self):
        self.expires = time.monotonic() + 120


class Dialogue:
    def __init__(self):
        self.refs = {}

    def get(self, source):
        ref = self.refs.get(source)
        if not ref or ref.expires <= time.monotonic():
            ref = self.refs[source] = Reference()
            ref.touch()
        return ref

    def set(self, source, **kwargs):
        ref = self.refs[source] = Reference(**kwargs)
        ref.touch()
        return ref
