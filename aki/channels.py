"""Resolve a spoken YouTube request locally. Network data never becomes a command."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree

from . import youtube as yt
from .basic import YT
from .core import Clarify, clean

ATOM = "{http://www.w3.org/2005/Atom}"
YT_NS = "{http://www.youtube.com/xml/schemas/2015}"
UNSURE = "Не удалось подтвердить канал и даты публикации. Видео не открыто."
NUMBER = r"[1-5]|один|два|три|четыре|пять|первый|второй|третий|четвертый|пятый"
ANSWERS = re.compile(
    r"(?:(?:выбери|открой|давай) )?(?:канал )?(?:номер )?("
    + NUMBER
    + r")(?: канал| вариант)?"
)


@dataclass(frozen=True)
class Selection:
    options: tuple[yt.Channel, ...]
    playback: str
    silent: bool

    def followup(self, text):
        """A bare number is a channel choice only while this question is current."""
        if m := ANSWERS.fullmatch(clean(text)):
            return "выбери канал номер " + m[1]
        value = text.strip(" ,!?")
        if explicit(value):
            # The user may name the desired handle instead of its position.
            if self.playback:
                which = "предыдущий" if self.playback == "previous" else "последний"
                return f"включи {which} ролик с канала {value}"
            return "открой канал " + value
        return text


def publications(data, channel, now=None):
    """Reject an incomplete or mixed feed, including unverifiable entries."""
    now = now or datetime.now(UTC)
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
        # Public YouTube feeds may omit UC at the root only. Entries carry
        # the complete, case-sensitive ID and must all match the same channel.
        if (
            not re.fullmatch(yt.CHANNEL, channel)
            or root.tag != ATOM + "feed"
            or len(root.findall(YT_NS + "channelId")) != 1
            or root.findtext(YT_NS + "channelId") not in (channel, channel[2:])
        ):
            raise ValueError
        videos = {}
        for item in root.findall(ATOM + "entry"):
            video = item.findtext(YT_NS + "videoId") or ""
            if (
                len(item.findall(YT_NS + "channelId")) != 1
                or len(item.findall(YT_NS + "videoId")) != 1
                or item.findtext(YT_NS + "channelId") != channel
                or not re.fullmatch(yt.VIDEO, video)
                or video in videos
                or len(item.findall(ATOM + "published")) != 1
            ):
                raise ValueError
            date = datetime.fromisoformat(item.findtext(ATOM + "published") or "")
            if not date.tzinfo:
                raise ValueError
            videos[video] = date.astimezone(UTC)
        live = [(date, key) for key, date in videos.items() if date <= now]
        if not live or len({d for d, _ in live}) != len(live):
            raise ValueError
        return sorted(live, reverse=True)
    except (ParseError, ValueError, OverflowError):
        raise Clarify(UNSURE) from None


def fetch(channel):
    if not re.fullmatch(yt.CHANNEL, channel):
        raise Clarify(UNSURE)
    data = yt.read("/feeds/videos.xml", {"channel_id": channel}, limit=1_000_000)
    return publications(data, channel)


def explicit(value):
    return value.startswith("@") or bool(
        re.match(
            r"(?:\w+://|(?:[\w-]+\.)*youtube\.com/|youtu\.be/)", value, re.IGNORECASE
        )
    )


def resolve(name, db, cancelled):
    """An explicit URL or handle outranks aliases. Aliases outrank public search."""
    if explicit(name):
        return [yt.direct(yt.address(name))], True
    aliases = {}
    for alias, url in db.get("sites", {}).items():
        if clean(alias) == clean(name):
            try:
                path = yt.address(url)
            except Clarify:
                continue
            if cancelled():
                raise InterruptedError()
            card = yt.direct(path)
            aliases[card.key] = card
    if aliases:
        return list(aliases.values()), len(aliases) == 1
    return yt.search(name, cancelled)


def _show(e, card, playback, silent=False):
    if e.cancelled():
        raise InterruptedError()
    old = e.reference
    previous = old.video if old.channel == card.key else ""
    if not playback:
        e.desktop.site(yt.ORIGIN + "/channel/" + card.key)
        e.dialogue.set(e.origin, site="youtube", channel=card.key, video=previous)
        prefix = (
            "Открыл канал без выбора ролика." if silent else "Открыл канал на YouTube."
        )
        return prefix + (" " + card.label if card.title else "")
    if playback == "previous" and not previous:
        raise Clarify(
            "Предыдущий относительно какого ролика? Сначала выберите последний на этом канале."
        )
    feed = fetch(card.key)
    if playback == "previous":
        position = next((i for i, (_, key) in enumerate(feed) if key == previous), None)
        feed = feed[position + 1 :] if position is not None else []
        if not feed:
            raise Clarify("В ленте нет подтверждённого предыдущего ролика.")
    # Only skip positively identified unavailable/pending entries. A failed
    # lookup is not a reason to select an older, unrelated or unverified video.
    for date, video in feed[:5]:
        if e.cancelled():
            raise InterruptedError()
        check = yt.verify_video(card.key, video)
        if not check:
            continue
        if e.cancelled():
            raise InterruptedError()
        e.desktop.site(yt.ORIGIN + "/watch?v=" + video)
        e.dialogue.set(e.origin, site="youtube", channel=card.key, video=video)
        stamp = date.strftime("%d.%m.%Y, %H:%M UTC")
        if check == yt.PUBLIC_LINK:
            return (
                "Открыл ссылку на ролик от "
                + stamp
                + ". Для просмотра YouTube может запросить вход."
            )
        return "Открыл ролик от " + stamp + "."
    raise Clarify("Не удалось найти доступный опубликованный ролик в ленте канала.")


def install(e):
    def request(m):
        args = m.groupdict()
        name = (args.get("name") or "").strip(' ,«»"!?')
        ref = e.reference
        silent = bool(args.get("silent"))
        playback = ""
        if which := args.get("which"):
            playback = "previous" if clean(which).startswith("пред") else "latest"
        if not name or clean(name) == "этот":
            if not ref.channel:
                raise Clarify("Уточните канал. Какой канал открыть?")
            return _show(e, yt.Channel(ref.channel, ""), playback, silent)
        # Invalidate stale identity before a new lookup, even on timeout.
        e.dialogue.set(e.origin)
        if (
            not (args.get("before") or args.get("after") or explicit(name))
            and ref.site != "youtube"
            and e.db.get("video_platform", "youtube") != "youtube"
        ):
            raise Clarify(
                "На какой площадке открыть канал? Скажите «Открой канал … на YouTube»."
            )
        cards, certain = resolve(name, e.db, e.cancelled)
        if e.cancelled():
            raise InterruptedError()
        if not certain:
            options = tuple(cards[:5])
            e.dialogue.set(
                e.origin, site="youtube", selection=Selection(options, playback, silent)
            )
            lines = [f"{idx}. {card.label}" for idx, card in enumerate(options, 1)]
            hint = "Какой канал выбрать? Скажите номер или уточните @handle."
            if playback:
                hint += " После выбора проверю ролик."
            raise Clarify(hint + "\n" + "\n".join(lines))
        if cards[0].key == ref.channel:
            e.dialogue.set(
                e.origin, site="youtube", channel=ref.channel, video=ref.video
            )
        return _show(e, cards[0], playback, silent)

    def choose(m):
        ref = e.reference
        question = ref.selection
        if not question:
            raise Clarify("Нет активного выбора канала. Назовите канал ещё раз.")
        numbers = ("один", "два", "три", "четыре", "пять")
        order = ("первый", "второй", "третий", "четвертый", "пятый")
        word = m[1]
        index = (
            int(word) - 1
            if word.isdigit()
            else (numbers if word in numbers else order).index(word)
        )
        if index >= len(question.options):
            raise Clarify("Такого номера нет. Выберите номер из списка.")
        ref.selection = None
        return _show(e, question.options[index], question.playback, question.silent)

    prefix = r"(?:(?P<before>" + YT + r") )?"
    suffix = r"(?: на (?P<after>" + YT + r"))?"
    e.register(
        "channel",
        r"(?:открой|зайди на|зайти на|перейди на|найди) "
        + prefix
        + r"(?:этот )?канал(?: (?P<name>(?!(?:но |и )?не (?:включай|запускай)|на "
        + YT
        + r"$).{1,300}?))?"
        + suffix
        + r"(?P<silent>,? (?:но |и )?не (?:включай|запускай) (?:видео|видя|ролик))?",
        request,
        "Зайди на канал Наука",
        remote=False,
    )
    e.register(
        "video_by_date",
        r"(?:на этом канале )?(?:включи|открой|покажи|запусти) (?:там |на этом канале )?"
        r"(?P<which>последний|новейший|самый свежий|предыдущий|предыдущие|последнее|предыдущее)"
        r"(?: (?:выложенн(?:ый|ое|ой)|опубликованн(?:ый|ое)))?"
        r"(?: (?:ролик[а]?|видео|выпуск))?(?: (?:там|на этом канале|с этого канала)|"
        r" (?:с канала|на канале|от канала) "
        + prefix
        + r"(?P<name>.{1,300}?))?"
        + suffix,
        request,
        "Включи последний ролик с канала Наука",
        remote=False,
    )
    e.register(
        "channel_pick",
        r"(?:(?:выбери|открой) )?канал (?:номер )?(" + NUMBER + r")",
        choose,
        "Выбери канал номер два",
        remote=False,
    )
