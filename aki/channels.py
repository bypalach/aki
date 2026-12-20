"""Open known YouTube channels, then navigate by publication date, never rank."""

from datetime import datetime, timezone
import re
from xml.etree.ElementTree import ParseError

import requests
from defusedxml import ElementTree

from .basic import YT
from .core import Clarify, clean

ATOM = "{http://www.w3.org/2005/Atom}"
YT_NS = "{http://www.youtube.com/xml/schemas/2015}"
CHANNEL = r"UC[A-Za-z0-9_-]{22}"
BOOKMARK = re.compile(r"https://(?:www\.)?youtube\.com/channel/(" + CHANNEL + r")/?")
# https://www.youtube.com/user/pognalishow
DIMA = "UCwipTluVS2mjuhPtx2WU7eQ"
ALIASES = {
    name: DIMA
    for name in (
        "димы масленникова",
        "дима масленников",
        "дмитрия масленникова",
        "дмитрий масленников",
        "димы масленикова",
        "дима маслеников",
        "масленникова",
        "pognalishow",
        "@pognalishow",
    )
}
UNSURE = "Не удалось подтвердить канал и даты публикации. Видео не открыто."


def publications(data, channel, now=None):
    """Reject an incomplete or mixed feed, including unverifiable entries."""
    now = now or datetime.now(timezone.utc)
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
        if root.tag != ATOM + "feed" or root.findtext(YT_NS + "channelId") != channel:
            raise ValueError
        videos = {}
        for item in root.findall(ATOM + "entry"):
            video = item.findtext(YT_NS + "videoId") or ""
            if (
                item.findtext(YT_NS + "channelId") != channel
                or not re.fullmatch("[A-Za-z0-9_-]{11}", video)
                or video in videos
                or len(item.findall(ATOM + "published")) != 1
            ):
                raise ValueError
            date = datetime.fromisoformat(item.findtext(ATOM + "published") or "")
            if not date.tzinfo:
                raise ValueError
            videos[video] = date.astimezone(timezone.utc)
        live = [(date, key) for key, date in videos.items() if date <= now]
        if not live or len({d for d, _ in live}) != len(live):
            raise ValueError
        return sorted(live, reverse=True)
    except (ParseError, ValueError, OverflowError):
        raise Clarify(UNSURE) from None


def fetch(channel):
    if not re.fullmatch(CHANNEL, channel):
        raise Clarify(UNSURE)
    try:
        with requests.get(
            "https://www.youtube.com/feeds/videos.xml",
            params={"channel_id": channel},
            timeout=(4, 8),
            stream=True,
            allow_redirects=False,
        ) as r:
            if r.status_code != 200:
                raise Clarify(UNSURE)
            data = bytearray()
            for block in r.iter_content(16384):
                data.extend(block)
                if len(data) > 1_000_000:
                    raise Clarify(UNSURE)
            return publications(bytes(data), channel)
    except requests.RequestException:
        raise Clarify("Лента YouTube недоступна. Видео не открыто.") from None


def resolve(name, db):
    ids = {ALIASES[name]} if name in ALIASES else set()
    for alias, url in db.get("sites", {}).items():
        if clean(alias) == name and (match := BOOKMARK.fullmatch(url)):
            ids.add(match[1])
    if len(ids) != 1:
        raise Clarify(
            "Уточните канал. Добавьте закладку с его именем и ссылкой youtube.com/channel/UC…"
        )
    return ids.pop()


def install(e):
    def channel(m):
        ref = e.reference
        name = (m["name"] or "").strip(" ,")
        explicit = m["before"] or m["after"]
        if (
            not explicit
            and ref.site != "youtube"
            and e.db.get("video_platform", "youtube") != "youtube"
        ):
            raise Clarify(
                "На какой площадке открыть канал? Скажите «Открой канал … на YouTube»."
            )
        if name and name != "этот":
            # A failed new identity must not fall back to a stale channel later.
            e.dialogue.set(e.origin)
            key = resolve(name, e.db)
        elif not ref.channel:
            raise Clarify("Какой канал открыть? Назовите канал и площадку.")
        else:
            key = ref.channel
        if e.cancelled():
            raise InterruptedError()
        e.desktop.site("https://www.youtube.com/channel/" + key)
        e.dialogue.set(
            e.origin,
            site="youtube",
            channel=key,
            video=ref.video if key == ref.channel else "",
        )
        return (
            "Открыл канал на YouTube."
            if not m["silent"]
            else "Открыл канал без выбора ролика."
        )

    def play(m):
        ref = e.reference
        if not ref.channel:
            raise Clarify("Уточните канал. Сначала откройте его по имени.")
        previous = m["which"].startswith("пред")
        if previous and not ref.video:
            raise Clarify(
                "Предыдущий относительно какого ролика? Сначала выберите последний на этом канале."
            )
        feed = fetch(ref.channel)
        idx = 0
        if previous:
            matches = [i for i, (_, v) in enumerate(feed) if v == ref.video]
            if not matches or matches[0] + 1 >= len(feed):
                raise Clarify("В ленте нет подтверждённого предыдущего ролика.")
            idx = matches[0] + 1
        date, video = feed[idx]
        if e.cancelled():
            raise InterruptedError()
        e.desktop.site("https://www.youtube.com/watch?v=" + video)
        ref.video = video
        ref.touch()
        return "Открыл ролик от " + date.strftime("%d.%m.%Y, %H:%M UTC") + "."

    e.register(
        "channel",
        r"(?:открой|зайди на|зайти на|перейди на|найди) (?:(?P<before>"
        + YT
        + r") )?(?:этот )?канал"
        r"(?: (?P<name>(?!(?:но |и )?не (?:включай|запускай)|на "
        + YT
        + r"$).{1,95}?))?(?: на (?P<after>"
        + YT
        + r"))?"
        r"(?P<silent>,? (?:но |и )?не (?:включай|запускай) (?:видео|видя|ролик))?",
        channel,
        "Зайди на канал Димы Масленникова",
        remote=False,
    )
    e.register(
        "video_by_date",
        r"(?:на этом канале )?(?:включи|открой|покажи|запусти) (?:там |на этом канале )?"
        r"(?P<which>последний|новейший|самый свежий|предыдущий|предыдущие|последнее|предыдущее)"
        r"(?: (?:выложенн(?:ый|ое|ой)|опубликованн(?:ый|ое)))?"
        r"(?: (?:ролик[а]?|видео|выпуск))?(?: (?:там|на этом канале|с этого канала))?",
        play,
        "Включи последний выложенный ролик",
        remote=False,
    )
