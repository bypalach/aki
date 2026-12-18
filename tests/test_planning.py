from datetime import datetime
from contextlib import closing
import pytest
from aki.planning import parse_clock, next_time
from aki.storage import Store
from aki.assistant import create


@pytest.mark.parametrize(
    "text,expected",
    [
        ("07:30", (7, 30)),
        ("семь тридцать", (7, 30)),
        ("двадцать один час сорок две минуты", (21, 42)),
        ("восемь вечера", (20, 0)),
        ("7 утра", (7, 0)),
        ("пять ноль три", (5, 3)),
        ("полдень", (12, 0)),
        ("половина восьмого утра", (7, 30)),
        ("полвосьмого вечера", (19, 30)),
        ("двадцать часов две минуты", (20, 2)),
        ("полночь", (0, 0)),
        ("двенадцать ночи", (0, 0)),
        ("семь часов десять минут утра", (7, 10)),
        ("ноль ноль", (0, 0)),
        ("8 45", (8, 45)),
    ],
)
def test_spoken(text, expected):
    assert parse_clock(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "вкучную",
        "24:00",
        "25:13",
        "двадцать пять часов",
        "один сто",
        "тринадцать утра",
        "7:60",
    ],
)
def test_wrong(text):
    with pytest.raises(ValueError):
        parse_clock(text)


def test_new_year():
    moment = datetime(2027, 12, 31, 23, 59)
    assert datetime.fromtimestamp(next_time(None, "ноль ноль", moment)) == datetime(
        2028, 1, 1
    )
    with pytest.raises(ValueError):
        next_time("сегодня", "21:00", moment)


def test_appointments(tmp_path):
    with closing(Store(tmp_path)) as db:
        e = create(db)
        for cmd in (
            "поставь будильник на семь тридцать",
            "напомни завтра в неопределенное время проверить проект",
            "напомни завтра в девять утра позвонить маме",
            "напомни послезавтра в 10:30 проверить проект",
        ):
            e.run(cmd)
        rows = db.rows("alarm")
        assert len(rows) == 3
        assert rows[0][1] == "проверить проект" and rows[1][1] == "позвонить маме"
        assert datetime.fromtimestamp(rows[0][2]).hour == 10
        assert e.ai.model is None
        assert "Недоступно" in e.run("напомни завтра в 10:00 что-нибудь", "phone")


@pytest.mark.parametrize(
    "text,seconds,body",
    [
        ("пять минут", 300, ""),
        ("час", 3600, ""),
        ("четверть часа", 900, ""),
        ("полтора часа", 5400, ""),
        ("полчаса", 1800, ""),
        ("полторы минуты", 90, ""),
        ("час и пять минут", 3900, ""),
        ("минуту Пора отдохнуть", 60, "Пора отдохнуть"),
        ("одну минуту и 15 секунд", 75, ""),
        ("два часа двадцать три минуты и семь секунд", 8587, ""),
        ("1 час 40 минут Собрать рюкзак", 6000, "Собрать рюкзак"),
    ],
)
def test_duration(text, seconds, body):
    from aki.planning import parse_duration

    assert parse_duration(text) == (seconds, body)


def test_timer_status_and_cancel(tmp_path):
    from aki.storage import Store
    from aki.assistant import create

    db = Store(tmp_path)
    e = create(db)
    assert e.run("Таймер на полчаса").startswith("Напомню")
    assert e.run("Напомни мне через час и пять минут Позвони Ире").startswith("Напомню")
    assert "30 минут" in e.run("Сколько осталось на таймере?")
    assert e.run("Отмени последний таймер") == "Отменено."
    assert e.run("Отмени таймер", "phone") == "Недоступно из этого источника."
    e.confirm = lambda *_: True
    assert "отменён" in e.run("Отмени таймер")
    assert "нет" in e.run("покажи таймер")
    assert [r[1] for r in db.rows("alarm")] == ["Позвони Ире"]
    db.close()
