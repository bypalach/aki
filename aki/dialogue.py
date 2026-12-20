"""Short, source-scoped references. No persistence, transcript or LLM."""

from dataclasses import dataclass
import re
import time

PREFIX = re.compile(
    r"^(?:а теперь|теперь|ну|короче|м{2,}|пожалуйста|можешь|давай)[, ]+", re.I
)
OPENING = re.compile(r"^(открой|покажи|запусти|зайди|перейди)(?:[- ]ка)?[, ]+", re.I)
PAUSE = re.compile(r"^(?:мне|пожалуйста|м{2,}|ну|короче)[, ]+", re.I)
DATA = re.compile(
    r"^(?:найди|поищи|загугли|ищи|напечатай|введи текст|запиши|скопируй в буфер|запомни|прочитай|отправь) ",
    re.I,
)


def spoken_request(text):
    """Remove discourse markers only before an imperative or its opening target."""
    text = " ".join(text.split())
    rest = text
    while m := PREFIX.match(rest):
        rest = rest[m.end() :]
    if not rest:
        return text
    if m := OPENING.match(rest):
        tail = rest[m.end() :]
        while gap := PAUSE.match(tail):
            tail = tail[gap.end() :]
        rest = m[1] + " " + tail
    if not DATA.match(rest):
        rest = re.sub(r"[, ]+пожалуйста$", "", rest, flags=re.I)
    return rest


# Vosk sometimes joins «ролик с» into one word and confuses case endings.
# Restrict repairs to the object of a dated-video request, before a name.
_VIDEO_HEADER = re.compile(
    r"^((?:на этом канале )?(?:покажи|открой|включи|запусти) (?:там |на этом канале )?)"
    r"(последн(?:ий|ие|ее|яя)|предыдущ(?:ий|ие|ее|ей)) "
    r"(ролекс(?= канала .)|(?:ролика?|видео|видя)(?=$| (?:с канала |на канале |от канала |на этом канале$|там$)))",
    re.IGNORECASE,
)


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
