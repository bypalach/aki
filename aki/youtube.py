"""Read public YouTube pages as data. No API key, JavaScript execution or external hosts."""

import json
import re
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit

import requests

from .core import Clarify
from .storage import SECRET

ORIGIN = "https://www.youtube.com"
CHANNEL = r"UC[A-Za-z0-9_-]{22}"
VIDEO = r"[A-Za-z0-9_-]{11}"
HOSTS = {"www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com"}
TABS = {"videos", "shorts", "streams", "featured", "playlists", "about", "community"}
HANDLE = re.compile(r"@[\w.·\-\u0300-\u036f]{1,64}", re.UNICODE)
UNCONFIRMED = (
    "Не удалось подтвердить канал на YouTube. Проверьте название или укажите @handle."
)
OFFLINE = "YouTube не ответил. Проверьте доступ к сайту и повторите."
BLOCKED = "YouTube не предоставил данные. Проверьте доступ к сайту."
NODATA = "YouTube не показал результаты поиска каналов. Попробуйте @handle или ссылку на канал."


def read(path, params=None, *, limit=6_000_000, _redirects=2):
    """Only callers in this module build paths. Never follow redirects off YouTube."""
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("Некорректный адрес YouTube.")
    deadline = time.monotonic() + 18
    try:
        with requests.get(
            ORIGIN + path,
            params=params,
            stream=True,
            timeout=(4, 8),
            allow_redirects=False,
            headers={"Accept-Language": "ru,en;q=0.7"},
        ) as response:
            # Legacy /user/ and /c/ links can move to a canonical handle.
            # Rebuild the URL from an allowlisted channel path; consent, login
            # and unrelated websites are never followed.
            if (
                response.status_code in (301, 302, 303, 307, 308)
                and _redirects
                and path.startswith(("/user/", "/c/", "/@"))
            ):
                location = response.headers.get("Location", "")
                if location.startswith("/") and not location.startswith("//"):
                    location = ORIGIN + location
                target = quote(address(location), safe="/@.-_")
                return read(target, limit=limit, _redirects=_redirects - 1)
            if response.status_code == 404:
                raise Clarify("На YouTube этот адрес не найден.")
            if response.status_code != 200:
                raise Clarify(BLOCKED)
            data = bytearray()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > limit or time.monotonic() > deadline:
                    raise Clarify(OFFLINE)
            return bytes(data)
    except requests.RequestException:
        raise Clarify(OFFLINE) from None


def _text(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    for key in ("simpleText", "content"):
        if isinstance(value.get(key), str):
            return value[key]
    return "".join(
        x.get("text", "")
        for x in _list(value.get("runs"))
        if isinstance(x, dict) and isinstance(x.get("text"), str)
    )


def caption(value):
    # Treat all display strings as untrusted, including bidi override characters.
    title = " ".join("".join(c for c in value if c.isprintable()).split())[:100]
    return "" if SECRET.search(title) else title


@dataclass(frozen=True)
class Channel:
    key: str
    title: str
    handle: str = ""

    def __post_init__(self):
        if not re.fullmatch(CHANNEL, self.key):
            raise Clarify(UNCONFIRMED)

    @property
    def label(self):
        return f"{self.title or 'Канал'} • {self.handle or self.key}"


def _json(page, variable):
    # raw_decode consumes one JSON value only. Everything after it is ignored.
    marker = re.compile(
        r"(?:\b(?:var\s+)?"
        + variable
        + r'\b|window\s*\[\s*["\']'
        + variable
        + r'["\']\s*\])\s*=\s*'
    )
    for m in marker.finditer(page):
        if not page.startswith("{", m.end()):
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(page, m.end())
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict):
            return obj
    return {}


def _at(node, *keys):
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _list(value):
    return value if isinstance(value, list) else []


def _handle(value):
    if not isinstance(value, str):
        return ""
    token = unquote(value.split("/")[-1])
    return token if HANDLE.fullmatch(token) else ""


def _renderer(row):
    card = _at(row, "channelRenderer")
    if isinstance(card, dict):
        endpoint = _at(card, "navigationEndpoint", "browseEndpoint")
        key = card.get("channelId")
        other = _at(endpoint, "browseId")
        if key and other and key != other:
            return None
        key = key or other
        title = _text(card.get("title"))
        handle = (
            _handle(_at(endpoint, "canonicalBaseUrl"))
            or _handle(_text(card.get("subscriberCountText")))
            or _handle(_text(card.get("videoCountText")))
        )
    else:
        card = _at(row, "lockupViewModel")
        if _at(card, "contentType") != "LOCKUP_CONTENT_TYPE_CHANNEL":
            return None
        key = card.get("contentId")
        meta = _at(card, "metadata", "lockupMetadataViewModel")
        title = _text(_at(meta, "title"))
        rows = _at(meta, "metadata", "contentMetadataViewModel", "metadataRows")
        parts = [
            _text(_at(p, "text"))
            for r in _list(rows)
            for p in _list(_at(r, "metadataParts"))
        ]
        handle = next((h for t in parts if (h := _handle(t))), "")
    if not isinstance(key, str) or not re.fullmatch(CHANNEL, key) or not caption(title):
        return None
    return Channel(key, caption(title), handle)


def search_results(page):
    """Read only channel cards in the main results column, never owners of videos."""
    contents = _json(page, "ytInitialData").get("contents")
    main = (
        _at(contents, "twoColumnSearchResultsRenderer", "primaryContents")
        or _at(contents, "singleColumnSearchResultsRenderer", "primaryContents")
        or _at(contents, "singleColumnSearchResultsRenderer")
    )
    sections = _at(main, "sectionListRenderer", "contents")
    if not isinstance(sections, list):
        raise Clarify(NODATA)
    found = {}
    for section in sections:
        items = _at(section, "itemSectionRenderer", "contents")
        for item in items if isinstance(items, list) else [section]:
            card = _renderer(item)
            if card:
                found.setdefault(card.key, card)
    return list(found.values())


class _Header(HTMLParser):
    """Extract channel identity only from the channel page's own metadata."""

    def __init__(self):
        super().__init__()
        self.ids = set()
        self.title = ""

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "meta" and attr.get("itemprop") in ("identifier", "channelId"):
            self.ids.add(attr.get("content") or "")
        if tag == "link" and attr.get("rel") == "canonical":
            m = re.fullmatch(
                r"https://(?:www\.)?youtube\.com/channel/(" + CHANNEL + r")/?",
                attr.get("href") or "",
            )
            if m:
                self.ids.add(m[1])
        if tag == "meta" and attr.get("property") == "og:title":
            self.title = attr.get("content") or ""


def from_page(page, expected_handle=""):
    header = _Header()
    header.feed(re.split(r"</head\s*>", page, maxsplit=1, flags=re.IGNORECASE)[0])
    meta = _at(_json(page, "ytInitialData"), "metadata", "channelMetadataRenderer")
    ids = header.ids
    extra = _at(meta, "externalId")
    if isinstance(extra, str):
        ids.add(extra)
    ids = {key for key in ids if re.fullmatch(CHANNEL, key)}
    if len(ids) != 1:
        raise Clarify(UNCONFIRMED)
    handle = _handle(_at(meta, "vanityChannelUrl"))
    if expected_handle and handle and handle.casefold() != expected_handle.casefold():
        raise Clarify(UNCONFIRMED)
    title = caption(_text(_at(meta, "title")) or header.title)
    return Channel(ids.pop(), title, handle or expected_handle)


def address(value):
    """Reduce a channel URL or handle to a validated canonical path. Discard URL parameters."""
    if value.startswith("@"):
        parts = [value]
    else:
        if re.match(r"^(?:(?:www|m|music)\.)?youtube\.com/", value, re.IGNORECASE):
            value = "https://" + value
        try:
            parsed = urlsplit(value)
        except ValueError:
            raise Clarify(UNCONFIRMED) from None
        if parsed.scheme not in ("https", "http") or parsed.netloc.lower() not in HOSTS:
            raise Clarify("Нужна ссылка на канал YouTube или его @handle.")
        parts = unquote(parsed.path.strip("/")).split("/")
    if (
        len(parts) > 1
        and parts[-1] in TABS
        and (len(parts) > 2 or parts[0].startswith("@"))
    ):
        parts.pop()
    if len(parts) == 1 and HANDLE.fullmatch(parts[0]):
        return "/" + parts[0]
    if len(parts) == 2:
        kind, token = parts
        if kind == "channel" and re.fullmatch(CHANNEL, token):
            return "/channel/" + token
        if kind in ("user", "c") and re.fullmatch(r"[\w-][\w.-]{0,99}", token):
            return "/" + kind + "/" + token
    raise Clarify("Укажите страницу канала YouTube, а не видео или плейлист.")


def direct(path):
    if path.startswith("/channel/"):
        return Channel(path.split("/")[-1], "")
    page = read(quote(path, safe="/@.-_")).decode("utf-8", "replace")
    return from_page(page, path[1:] if path.startswith("/@") else "")


@lru_cache(maxsize=1)
def _morph():
    from pymorphy3 import MorphAnalyzer
    from pymorphy3_dicts_ru import get_path

    return MorphAnalyzer(path=get_path(), lang="ru")


@lru_cache(maxsize=512)
def _nominative(word):
    if not re.fullmatch(r"[а-я]{3,40}", word):
        return word
    candidates = _morph().parse(word)
    # Prefer proper names. Keep number and gender, including women's surnames.
    named = [p for p in candidates if "Name" in p.tag or "Surn" in p.tag]
    for item in named or candidates[:1]:
        if item.tag.number == "plur" and not named:
            return word
        if item.tag.case in {"gent", "datv", "accs", "ablt", "loct"}:
            form = item.inflect({"nomn"})
            if form:
                return form.word.replace("ё", "е")
        if item.tag.case == "nomn":
            return word
    return word


def normalized(text):
    folded = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", folded))


def nominative(text):
    return " ".join(_nominative(token) for token in normalized(text).split())


def _rank(query, inflected, item):
    title = normalized(item.title)
    compact = title.replace(" ", "")
    exact = {query.replace(" ", ""), inflected.replace(" ", "")}
    if title == query or title == inflected:
        return 3
    if compact and compact in exact:
        return 2
    handle = normalized(item.handle).replace(" ", "")
    if handle and handle in exact:
        return 1
    if not compact or len(compact) > 150:
        return 0
    for spelling in exact:
        if (
            len(spelling) >= 3
            and compact.startswith(spelling)
            and len(compact) <= len(spelling) + 9
        ) or (
            len(spelling) >= 4
            and (
                SequenceMatcher(None, spelling, compact).ratio() >= 0.82
                or spelling in compact
                and len(compact) <= len(spelling) + 9
            )
        ):
            return 1
    return 0


def search(name, cancelled=lambda: False):
    query = normalized(name)
    if not query or len(query) > 120:
        raise Clarify("Уточните название канала.")
    form = nominative(query)
    found = {}
    for term in dict.fromkeys((form, query)):
        if cancelled():
            raise InterruptedError()
        # The public YouTube "Channels" search filter. Only this query goes online.
        html = read("/results", {"search_query": term, "sp": "EgIQAg=="}).decode(
            "utf-8", "replace"
        )
        for item in search_results(html):
            found.setdefault(item.key, item)
    ranked = sorted(
        ((_rank(query, form, x), x) for x in found.values()), key=lambda pair: -pair[0]
    )
    suitable = [x for strength, x in ranked if strength]
    if not suitable:
        raise Clarify("Канал не найден. Уточните название или укажите @handle.")
    return suitable, len(suitable) == 1 and ranked[0][0] >= 2


PUBLIC_LINK = "public_link"


def _public_link(channel, video):
    """Validate public YouTube embed metadata when the anonymous page has no player.

    This confirms only a public link, never the user's playback permissions.
    Never interpret embed HTML or pass an external URL to a browser.
    """
    message = (
        "Не удалось подтвердить публичную ссылку на ролик. Проверьте доступ к YouTube."
    )
    data = read(
        "/oembed", {"url": ORIGIN + "/watch?v=" + video, "format": "json"}, limit=64000
    )
    try:
        item = json.loads(data)
    except (ValueError, RecursionError):
        raise Clarify(message) from None
    author = _at(item, "author_url")
    thumb = _at(item, "thumbnail_url")
    if (
        _at(item, "type") != "video"
        or _at(item, "provider_name") != "YouTube"
        or not isinstance(author, str)
        or not isinstance(thumb, str)
        or not re.fullmatch(
            r"https://i[0-9]*\.ytimg\.com/vi(?:_webp)?/"
            + re.escape(video)
            + "/[^/?#]+",
            thumb,
        )
        or direct(address(author)).key != channel
    ):
        raise Clarify(message)
    return PUBLIC_LINK


def verify_video(channel, video):
    """Check player identity first. A public link alone cannot prove playback."""
    if not re.fullmatch(CHANNEL, channel) or not re.fullmatch(VIDEO, video):
        raise Clarify(UNCONFIRMED)
    page = read("/watch", {"v": video}).decode("utf-8", "replace")
    player = _json(page, "ytInitialPlayerResponse")
    details = player.get("videoDetails")
    status = _at(player, "playabilityStatus", "status")
    if status == "LOGIN_REQUIRED" and details is None:
        return _public_link(channel, video)
    if _at(details, "videoId") != video or _at(details, "channelId") != channel:
        raise Clarify(
            "Не удалось подтвердить доступность и автора видео. Воспроизведение отменено."
        )
    if status == "LIVE_STREAM_OFFLINE" or any(
        details.get(flag) is True for flag in ("isUpcoming", "isPrivate", "isLive")
    ):
        return False
    if status != "OK":
        raise Clarify(
            "YouTube не подтвердил, что ролик доступен. Воспроизведение отменено."
        )
    return True
