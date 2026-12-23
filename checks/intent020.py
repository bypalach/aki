"""Deterministic text-only benchmark. Never call an action or the OS."""

from contextlib import closing
import json
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import Mock

from aki import __version__
from aki.assistant import create
from aki.basic import number
from aki.catalog import names_for
from aki.storage import Store


def corpus():
    targets = {
        "discord": "Дискорд|Discord|дис корд|Дискорда",
        "telegram": "Телеграм|Telegram|телеграмм|телегу",
        "chrome": "Chrome|Хром|Гугл Хром",
        "steam": "Стим|Steam|Стима",
        "edge": "Эдж|Edge",
        "firefox": "Файрфокс|Firefox",
        "spotify": "Spotify|Спотифай",
        "visual studio code": "Visual Studio Code|ви эс код",
        "word": "Ворд|Word",
        "excel": "Эксель|Excel",
    }
    for app, spellings in targets.items():
        for target in spellings.split("|"):
            for start in (
                "Открой",
                "Аки, запусти",
                "Можешь открыть мне",
                "Аки, зайди пожалуйста в",
                "Так, открой-ка мне",
                "Слушай, можешь запустить",
                "Ну, включи",
                "Эй, Аки, ты можешь мне открыть",
                "Будь добра, открой",
                "Сможешь запустить",
                "Давай открой",
                "Можешь, пожалуйста, зайти в",
                "Аки запусти-ка",
                "Теперь открой",
                "Ну вот, запусти",
                "Будь любезна, запусти мне",
            ):
                yield f"{start} {target}", "app", app
            for start in (
                "Переключись на",
                "Аки, перейди в окно",
                "Можешь переключиться на",
                "Переключи меня на",
            ):
                yield f"{start} {target}", "desk_switch", app
            for start in (
                "Не открывай",
                "Не закрывай",
                "Можешь не запускать",
                "Аки, не включай",
                "Пожалуйста, не открывай",
            ):
                yield f"{start} {target}", None, None
    for app, spellings in {
        "discord": "Дискорд|Discord",
        "steam": "Стим|Steam",
        "chrome": "Хром|Chrome",
        "telegram": "Телеграм|Telegram",
    }.items():
        for spelling in spellings.split("|"):
            for verb in ("Закрой", "Закрой окно", "Аки, закрой"):
                yield f"{verb} {spelling}", "close_app_window", app
    for skill, label in (("volume", "громкость"), ("brightness", "яркость")):
        for start in ("Установи", "Сделай", "Можешь установить", "Аки, сделай"):
            for value in range(0, 101, 5):
                yield f"{start} {label} на {value}%", skill, value
            for value, spoken in (
                (0, "ноль"),
                (1, "один"),
                (2, "два"),
                (11, "одиннадцать"),
                (22, "двадцать два"),
                (38, "тридцать восемь"),
                (44, "сорок четыре"),
                (53, "пятьдесят три"),
                (67, "шестьдесят семь"),
                (70, "семьдесят"),
                (86, "восемьдесят шесть"),
                (90, "девяносто"),
                (100, "сто"),
            ):
                yield f"{start} {label} на {spoken}", skill, value
    for start in ("Найди", "Поищи", "Аки, найди", "Пожалуйста, найди"):
        for place in ("там", "в интернете", "на ютубе"):
            for query in (
                "классическую музыку",
                "смешные ролики",
                "новости",
                "дисконт",
                "не открывай дискорд",
                "как создать сайт",
                "рецепт хлеба",
                "какой сегодня день",
                "курс английского",
                "видео для детей",
            ):
                yield f"{start} {place} {query}", "search", (place, query)
    for start in ("Скажи", "Подскажи", "Аки, скажи", "Можешь подсказать"):
        for question in ("который час", "сколько сейчас времени", "время"):
            yield f"{start} {question}?", "time", None
    for start in ("Аки, ", "Пожалуйста, ", "Теперь ", ""):
        for skill, phrases in (
            ("date", ("сегодняшняя дата", "какое сегодня число")),
            ("media", ("включи музыку", "следующий трек", "поставь на паузу")),
            ("sound", ("сделай потише", "выключи звук", "громче")),
            ("youtube", ("открой ютуб", "запусти YouTube")),
            ("window", ("сверни активное окно", "разверни это окно")),
        ):
            for phrase in phrases:
                yield start + phrase, skill, None


def measure(engine):
    samples = list(corpus())
    assert len(set(row[0] for row in samples)) == len(samples) >= 1000
    intents = args = exact = 0
    timings = []
    for phrase, skill, argument in samples:
        start = perf_counter_ns()
        parts = engine.split_sequence(phrase, "voice")
        found, match = engine.match(parts[0])
        timings.append((perf_counter_ns() - start) / 1e6)
        ok = len(parts) == 1 and (found.name if found else None) == skill
        intents += ok
        if argument is not None:
            args += 1
            if not ok:
                continue
            if skill in ("app", "desk_switch", "close_app_window"):
                exact += argument in names_for(match[1])
            elif skill == "search":
                exact += match.groups() == argument
            else:
                exact += number(match[1]) == argument
    timings.sort()
    return dict(
        version=__version__,
        total=len(samples),
        correct=intents,
        arguments=args,
        exact=exact,
        ms={
            str(p): round(timings[(len(samples) * p - 1) // 100], 3)
            for p in (50, 95, 99)
        },
    )


if __name__ == "__main__":
    with TemporaryDirectory() as temp, closing(Store(temp)) as db:
        print(json.dumps(measure(create(db, desktop=Mock()))))
