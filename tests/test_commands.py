import pytest
from aki.basic import install
from aki.core import Engine
from aki.storage import Store


class Safe:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def fake(*args):
            self.calls.append((name, *args))
            return "ok"

        return fake


@pytest.fixture
def e(tmp_path):
    engine = Engine(Store(tmp_path))
    install(engine, Safe())
    return engine


cases = (
    [
        ("youtube", f"{v} {n}")
        for v in (
            "открой",
            "запусти",
            "зайди на",
            "перейди на",
            "хочу посмотреть видео на",
            "открой мне",
            "теперь открой там",
        )
        for n in ("ютуб", "Ютубчик", "YouTube", "ютюб", "ю туб")
    ]
    + [
        ("volume", f"{v} громкость {n}")
        for v in ("сделай", "поставь", "установи", "измени")
        for n in (
            "на сорок процентов",
            "10%",
            "0",
            "сто",
            "на 55",
            "на двадцать один процент",
        )
    ]
    + [
        ("app", f"{v} {n}")
        for v in ("открой", "запусти", "открой мне")
        for n in (
            "Телеграм",
            "Discord",
            "браузер",
            "блокнот",
            "Steam",
            "проводник",
            "калькулятор",
        )
    ]
    + [
        (name, s)
        for name, variants in {
            "time": "время|сколько сейчас времени|который час|скажи время",
            "date": "дата|какое сегодня число|какая сегодня дата",
            "media": "пауза|следующий трек|предыдущий трек|поставь музыку|переключи трек",
            "sound": "включи звук|выключи звук|потише|сделай погромче|тише|сделай громче",
            "status": "загрузка процессора|нагрузка|состояние компьютера|статус",
            "power": "выключи компьютер|перезагрузи пк|заблокируй ноутбук",
            "search": "найди там музыку|поищи картинки котов|загугли нейросети|найди на ютубе рок",
            "keys": "закрой вкладку|обнови страницу|смени раскладку",
            "window": "сверни окно|закрой это окно|разверни активное окно",
            "brightness": "яркость на 60 процентов|сделай яркость на 5%",
        }.items()
        for s in variants.split("|")
    ]
)


@pytest.mark.parametrize("name,s", cases)
def test_variants(e, name, s):
    assert e.match("Аки, " + s + "!")[0].name == name
    assert not e.run("Аки, " + s).startswith("Не удалось")


def test_chain(e):
    assert (
        e.run("Аки, открой Discord, запусти игру и сделай громкость на 40 процентов")
        == "ok\nok\nok"
    )
    assert e.desktop.calls == [("app", "discord"), ("app", "игру"), ("volume", 40)]


def test_context(e):
    for s in [
        "Открой браузер",
        "Теперь открой там YouTube",
        "Найди там музыку для работы",
    ]:
        e.run(s)
    assert "youtube.com/results" in e.desktop.calls[-1][1]


def test_limits(e):
    for s in (
        "громкость 101",
        "удали все",
        "не выключи компьютер",
        "Аки, выключи компьютер",
    ):
        e.run(s)
    assert not e.desktop.calls


def test_unpunctuated_speech(e):
    assert (
        e.run(
            "слушай аки открой дискорд запусти игру и сделай громкость на сорок процентов",
            "voice",
        )
        == "ok\nok\nok"
    )
    assert e.desktop.calls == [("app", "дискорд"), ("app", "игру"), ("volume", 40)]


def test_payload_after_a_sequence_is_not_a_command(e):
    e.run("Открой браузер, найди погода и открой блокнот")
    assert e.desktop.calls[0] == ("app", "браузер")
    assert len(e.desktop.calls) == 2 and e.desktop.calls[1][0] == "site"
    assert e.desktop.calls[1][1].startswith("https://www.google.com/search?")


def test_spoken_compound_weather(e):
    e.register("weather", "покажи погоду", lambda m: "Прогноз", "Покажи погоду")
    response = e.run("Аки открой пожалуйста браузер и покажи погоду", "voice")
    assert response == "ok\nПрогноз" and e.desktop.calls == [("app", "браузер")]


@pytest.mark.parametrize(
    "name", ["блокнота", "калькулятора", "браузером", "браузеров", "браузеры"]
)
def test_asr_app_inflection(e, name):
    e.run("открой " + name, "voice")
    assert e.desktop.calls in [
        [("app", x)] for x in ["калькулятор", "блокнот", "браузер"]
    ]


def test_vosk_case_ending_for_computer_status(tmp_path):
    store = Store(tmp_path)
    engine = Engine(store)
    install(engine, Safe())
    assert engine.match("Состоянии компьютера")[0].name == "status"
    store.close()
