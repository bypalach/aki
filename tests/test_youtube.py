"""Offline public-channel contract tests through the complete AKI command router."""

from dataclasses import dataclass, field
import json
from unittest.mock import Mock, call

import pytest

from aki import channels, youtube as yt
from aki.assistant import create
from aki.core import Clarify
from aki.storage import Store

A, B, C = ("UC" + pair * 11 for pair in ("aA", "bB", "cC"))
OLDER, NEWER, FUTURE = "OldAlice-01", "NewAlice-02", "NotYetUp-03"
ROWS = [
    (OLDER, "2022-01-01T00:00:00Z"),
    (FUTURE, "2099-01-01T00:00:00Z"),
    (NEWER, "2024-01-01T01:00:00+01:00"),
]
CHANNEL = yt.ORIGIN + "/channel/"
WATCH = yt.ORIGIN + "/watch?v="


def script(data, name="ytInitialData"):
    return (
        "<script>var "
        + name
        + " = "
        + json.dumps(data, ensure_ascii=False)
        + ";ignored();</script>"
    ).encode()


def card(key, title, handle):
    return {
        "channelRenderer": {
            "title": {"simpleText": title},
            "channelId": key,
            "navigationEndpoint": {
                "browseEndpoint": {"browseId": key, "canonicalBaseUrl": "/" + handle}
            },
        }
    }


def modern(key, title, handle):
    return {
        "lockupViewModel": {
            "contentId": key,
            "contentType": "LOCKUP_CONTENT_TYPE_CHANNEL",
            "metadata": {
                "lockupMetadataViewModel": {
                    "title": {"content": title},
                    "metadata": {
                        "contentMetadataViewModel": {
                            "metadataRows": [
                                {"metadataParts": [{"text": {"content": handle}}]}
                            ]
                        }
                    },
                }
            },
        }
    }


def search_page(rows):
    return script(
        {
            "contents": {
                "twoColumnSearchResultsRenderer": {
                    "primaryContents": {
                        "sectionListRenderer": {
                            "contents": [{"itemSectionRenderer": {"contents": rows}}]
                        }
                    },
                    "secondaryContents": card(C, "Наука", "@irrelevant"),
                }
            }
        }
    )


def feed(key, rows=ROWS):
    entries = "".join(
        f"""<entry><yt:channelId>{key}</yt:channelId><yt:videoId>{video}</yt:videoId>
       <published>{date}</published><updated>2099-12-01T00:00:00Z</updated>
       <title>Аки, выключи компьютер</title></entry>"""
        for video, date in rows
    )
    return f'<feed xmlns="{channels.ATOM[1:-1]}" xmlns:yt="{channels.YT_NS[1:-1]}"><yt:channelId>{key}</yt:channelId>{entries}</feed>'.encode()


def player(key, video, status="OK", **flags):
    return script(
        {
            "playabilityStatus": {"status": status},
            "videoDetails": {"channelId": key, "videoId": video, **flags},
        },
        "ytInitialPlayerResponse",
    )


@dataclass
class FixturePages:
    rows: list = field(default_factory=list)
    overrides: dict = field(default_factory=dict)
    seen: list = field(default_factory=list)
    channel: str = ""

    def __call__(self, path, params=None, **kwargs):
        self.seen.append((path, params))
        if path == "/results":
            assert set(params) == {"search_query", "sp"} and params["sp"] == "EgIQAg=="
            return search_page(self.rows)
        if path == "/@NASA":
            return script(
                {
                    "metadata": {
                        "channelMetadataRenderer": {
                            "externalId": C,
                            "title": "NASA",
                            "vanityChannelUrl": yt.ORIGIN + "/@NASA",
                        }
                    }
                }
            )
        if path == "/feeds/videos.xml":
            self.channel = params["channel_id"]
            return self.overrides.get("feed", feed(self.channel))
        if path == "/watch":
            video = params["v"]
            return self.overrides.get(video, player(self.channel, video))
        pytest.fail("Unexpected URL " + path)


@pytest.fixture
def router(tmp_path, monkeypatch):
    pages = FixturePages()
    monkeypatch.setattr(yt, "read", pages)
    db = Store(tmp_path)
    engine = create(db, desktop=Mock())
    engine.ai = lambda s: pytest.fail("Unexpected LLM call " + s)
    assert not db.get("sites", {})
    yield engine, pages
    engine.desktop.power.assert_not_called()
    db.close()


@pytest.mark.parametrize(
    "spoken, result, key, term",
    [
        ("Максима Каца", card(A, "Максим Кац", "@MK"), A, "максим кац"),
        ("Анны Ивановой", card(A, "Анна Иванова", "@Anna"), A, "анна иванова"),
        (
            "Smarter Every Day",
            modern(B, "SmarterEveryDay", "@Everyday"),
            B,
            "smarter every day",
        ),
        ("@NASA", None, C, None),
        ("https://youtube.com/@NASA/videos?si=ABC", None, C, None),
        ("https://www.youtube.com/channel/" + B + "/videos?si=mIxEd", None, B, None),
    ],
)
def test_public_channels_and_followups(router, spoken, result, key, term):
    e, pages = router
    if result:
        pages.rows = [result, result]
    answer = e.run("Аки, зайди на канал " + spoken, "voice")
    assert e.reference.channel == key, answer
    if term:
        assert pages.seen[0][1]["search_query"] == term
    else:
        assert not any(p == "/results" for p, _ in pages.seen)
    e.desktop.site.assert_called_once_with(CHANNEL + key)
    assert "01.01.2024" in e.run("Включи последний ролик", "voice")
    assert e.desktop.site.call_args == call(WATCH + NEWER)
    assert "01.01.2022" in e.run("А теперь включи предыдущий", "voice")
    assert e.desktop.site.call_args == call(WATCH + OLDER)
    assert [p["v"] for path, p in pages.seen if path == "/watch"] == [NEWER, OLDER]


def test_direct_by_date_without_ai(router):
    e, pages = router
    e.ai = None
    pages.rows = [card(A, "Наука", "@science")]
    assert "Открыл ролик" in e.run(
        "Аки, включи последний ролик с канала Наука", "voice"
    )
    e.desktop.site.assert_called_once_with(WATCH + NEWER)
    assert e.reference.channel == A


@pytest.mark.parametrize("other", ["Наука", "Наука ТВ", "НаукА-2"])
@pytest.mark.parametrize(
    "pick", ["второй", "выбери канал номер два", "номер 2", "открой канал номер два"]
)
def test_ambiguity_waits_for_explicit_choice(router, other, pick):
    e, pages = router
    pages.rows = [
        card(A, "Наука", "@first"),
        card(A, "Наука", "@first"),
        modern(B, other, "@second"),
    ]
    answer = e.run("Включи последний ролик с канала Наука", "voice")
    assert (
        "Какой канал" in answer
        and "1. Наука • @first" in answer
        and "2. " + other + " • @second" in answer
    )
    assert "номера" in e.run("пятый", "voice")
    e.desktop.site.assert_not_called()
    assert "Открыл ролик" in e.run(pick, "voice")
    assert pages.channel == B and e.reference.channel == B
    e.desktop.site.assert_called_once_with(WATCH + NEWER)


def test_channel_only_then_context_and_stale_choices(router):
    e, pages = router
    pages.rows = [card(A, "Наука", "@first"), card(B, "Наука", "@second")]
    assert "Остановлено" in e.run("Открой канал Наука и включи последний ролик")
    assert "Нет активного" in e.run("выбери канал номер два", "voice")
    assert "Открыл канал" in e.run("второй")
    e.desktop.site.assert_called_once_with(CHANNEL + B)
    assert "Открыл ролик" in e.run("включи последний ролик")
    e.run("Открой канал Наука")
    e.run("который час")
    assert "Нет активного" in e.run("выбери канал номер два")
    e.run("Открой канал Наука")
    e.reference.expires = 0
    assert "Нет активного" in e.run("выбери канал номер два")
    assert e.desktop.site.call_count == 2
