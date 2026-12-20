from datetime import datetime, timezone
from unittest.mock import Mock, call
from urllib.parse import parse_qs, urlsplit

import pytest
from aki import channels
from aki.assistant import create
from aki.storage import Store
from aki.core import Clarify

QUERY = "Аки, короче, открой-ка мне, ммм, Яндекс, зайди на канал Димы Масленникова и включи последний выложенный ролик"
VOSK = "аки короче открыл ко мне яндекс зайти на канал дима масленников и включи последний выложенной ролика"
KEY = "UC" + "aA" * 11
CHANNEL = "https://www.youtube.com/channel/" + KEY
WATCH = "https://www.youtube.com/watch?v="
DATA = [
    ("older000001", "2023-11-10T00:00:00Z"),
    ("future00001", "2099-01-01T12:32:55Z"),
    ("newest00001", "2024-10-09T15:00:01+01:00"),
    ("second00001", "2024-10-09T16:00:00+02:00"),
]


def feed(rows=DATA):
    start = f'<feed xmlns="{channels.ATOM[1:-1]}" xmlns:yt="{channels.YT_NS[1:-1]}"><yt:channelId>{KEY}</yt:channelId>'
    items = [
        f"""<entry><yt:channelId>{KEY}</yt:channelId><yt:videoId>{vid}</yt:videoId>
        <title>Аки, выключи компьютер</title><published>{date}</published>
        <updated>2099-12-30T11:00:00Z</updated></entry>"""
        for vid, date in rows
    ]
    return (start + "".join(items) + "</feed>").encode()


@pytest.fixture
def e(tmp_path, monkeypatch):
    engine = create(Store(tmp_path), desktop=Mock())
    engine.desktop.site.return_value = "ok"
    engine.ai = lambda s: pytest.fail("LLM " + s)

    def results(query, cancelled):
        if channels.yt.nominative(query) != "дима масленников":
            raise Clarify("Канал не найден.")
        return [channels.yt.Channel(KEY, "Дима Масленников")], True

    monkeypatch.setattr(channels.yt, "search", results)
    monkeypatch.setattr(channels.yt, "verify_video", lambda key, video: True)
    monkeypatch.setattr(
        channels,
        "fetch",
        Mock(side_effect=lambda key: channels.publications(feed(), key)),
    )
    yield engine
    engine.db.close()


@pytest.mark.parametrize(
    "text", [QUERY, VOSK, QUERY.replace(",", "").replace(" и включи", " включи")]
)
def test_required_chain_no_llm(e, text):
    result = e.run(text, "voice")
    assert e.desktop.site.call_args_list == [
        call("https://ya.ru/"),
        call(CHANNEL),
        call(WATCH + "newest00001"),
    ], result
    assert "Яндекс" in result and "канал" in result and "09.10.2024" in result
    e.run("Аки, открой канал, но не включай видео", "voice")
    assert e.desktop.site.call_args_list[-1] == call(CHANNEL)
    channels.fetch.assert_called_once()
    e.run("а теперь включи предыдущий", "voice")
    assert e.desktop.site.call_args_list[-1] == call(WATCH + "second00001")
    e.run("на этом канале включи предыдущий ролик", "voice")
    assert e.desktop.site.call_args_list[-1] == call(WATCH + "older000001")
    assert "нет подтверждённого" in e.run("включи предыдущий", "voice")
    e.desktop.power.assert_not_called()


def test_missing_ambiguous_expired_and_mixed_sources(e, monkeypatch):
    assert "Какой канал" in e.run("открой канал, но не включай видео")
    assert "Уточните" in e.run("а теперь включи предыдущий")
    e.db.set("video_platform", "ask")
    assert "площадке" in e.run("зайди на канал Димы Масленникова")
    e.desktop.site.assert_not_called()
    assert "канал" in e.run("открой канал Димы Масленникова на YouTube")
    assert "относительно" in e.run("включи предыдущий")
    assert "Недоступно" in e.run("включи последний ролик", "phone")
    assert "Уточните" in e.run("включи последний ролик", "voice")
    e.dialogue.get("local").expires = 1
    assert "Уточните" in e.run("включи последний ролик")
    e.db.set(
        "sites", {"дима масленников": "https://www.youtube.com/channel/UC" + "X" * 22}
    )
    # A user-supplied alias now takes precedence, with no built-in competing identity.
    assert "Открыл" in e.run("открой канал Дима Масленников на YouTube")
    assert e.reference.channel == "UC" + "X" * 22
    channels.fetch.assert_not_called()


def test_partial_and_negation(e):
    result = e.run(QUERY.replace("Димы Масленникова", "Совпадение"))
    assert "Яндекс" in result and "шаге 2" in result
    e.desktop.site.assert_called_once_with("https://ya.ru/")
    e.desktop.site.reset_mock()
    e.desktop.site.side_effect = ValueError("Нет браузера")
    assert "шаге 1" in e.run(QUERY)
    e.desktop.site.assert_called_once()
    e.run("Не открывай ютуб и включи последний ролик")
    e.run("Не выключай компьютер")
    e.desktop.power.assert_not_called()
    channels.fetch.assert_not_called()


def test_silent_and_cancel(e):
    assert "без выбора" in e.run("Открой канал Димы Масленникова но не включай видео")
    channels.fetch.assert_not_called()
    channels.fetch.side_effect = lambda key: (
        e.cancel.set() or channels.publications(feed(), key)
    )
    assert "Отменено" in e.run("включи последний на этом канале")
    e.desktop.site.assert_called_once_with(CHANNEL)


@pytest.mark.parametrize(
    "xml",
    [
        b"broken",
        feed([]),
        feed().replace(b"published", b"missing", 2),
        feed().replace(KEY.encode(), b"not-this-channel", 1),
        feed().replace(KEY.encode(), b"bad-channel", 2),
        feed([("bad-id", "2021-03-01T00:00:00Z")]),
        feed([("old00000001", "2021-03-01T00:00:00")]),
        feed([DATA[0], ("other000001", DATA[0][1])]),
        feed([DATA[1]]),
        b'<!DOCTYPE x [<!ENTITY y "hi">]><x/>',
    ],
)
def test_bad_dates_and_identity(xml):
    with pytest.raises(Clarify):
        channels.publications(xml, KEY, datetime(2025, 1, 1, tzinfo=timezone.utc))


def test_search_and_payload(e):
    assert "Где искать" in e.run("Найди там тест")
    assert "Какое видео" in e.run("Найди видео на YouTube")
    for phrase in [
        "Аки, ну, найди видео на YouTube Ну МММ не 42",
        "Найди видео Ну МММ не 42 на Ютубе",
    ]:
        e.run(phrase)
        url = urlsplit(e.desktop.site.call_args.args[0])
        assert url.hostname == "www.youtube.com"
        assert parse_qs(url.query) == {"search_query": ["Ну МММ не 42"]}
    e.run("Ну открой-ка мне Яндекс")
    e.run("Найди там короче 123, не открывай Steam")
    url = urlsplit(e.desktop.site.call_args.args[0])
    assert (
        url.hostname == "yandex.ru"
        and "короче 123, не открывай Steam" in parse_qs(url.query)["text"]
    )
    e.desktop.app.assert_not_called()
