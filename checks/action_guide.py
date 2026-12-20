"""Generate a reproducible, conservative action count from the live registry."""

from pathlib import Path
from tempfile import TemporaryDirectory
from aki import places, window_actions as win, listening, utilities
from aki.assistant import create
from aki.storage import Store


def grouped(prefix, catalog, joined=(), omit=()):
    # Group by the operation, never by each value, program, key or locale.
    used = set(omit)
    for keys in joined:
        used.update(keys)
        yield tuple(prefix + k for k in keys)
    for key in catalog:
        if key not in used:
            yield (prefix + key,)


def groups():
    return {
        "Программы и Windows": [
            ("app",),
            ("apps_refresh",),
            tuple("place_" + k for k in {**places.SETTINGS, **places.TOOLS}),
            tuple("place_" + k for k in places.FOLDERS),
        ],
        "Каналы": [("channel",), ("video_by_date",)],
        "Браузер": list(
            grouped(
                "browser_",
                win.BROWSER,
                [
                    ("bookmark", "all_bookmarks"),
                    ("back", "forward"),
                    ("find_next", "find_prev"),
                    ("zoom_in", "zoom_out", "zoom_default"),
                ],
            )
        ),
        "Проводник": list(
            grouped(
                "desk_", win.EXPLORER, [("icons", "table")], ["new_folder", "rename"]
            )
        ),
        "Окно": list(
            grouped(
                "desk_",
                win.WINDOW,
                [
                    ("monitor", "monitor_left"),
                    ("snap_left", "snap_right", "snap_top", "snap_bottom"),
                ],
            )
        ),
        "Рабочий стол": list(
            grouped(
                "desk_",
                win.GLOBAL,
                [("magnifier", "magnifier_out", "magnifier_end")],
                ["minimize"],
            )
        ),
        "Медиасеансы": [
            *grouped(
                "player_", listening.COMMANDS, [("shuffle", "ordered")], ["start"]
            ),
            ("player_seek", "player_start"),
            ("player_rate",),
        ],
        "Устройства звука": [
            ("audio_" + k,) for k in ("inputs", "mic", "out", "volume")
        ],
        "Состояние ПК": list(grouped("pc_", utilities.METRICS)),
        "Буфер и снимки": [
            *grouped("clipboard_", utilities.CLIP, [("upper", "lower")]),
            ("capture_clip",),
        ],
        "Документы": [
            *grouped("files_", utilities.LISTS),
            ("file_info",),
            ("file_words",),
        ],
    }


def examples(engine):
    for key, names in places.PLACES.items():
        for name in names.split("|"):
            for verb in ("Зайди в", "Открой"):
                yield "place_" + key, verb + " " + name
    for prefix, data, scope in (
        ("browser_", win.BROWSER, "В Chrome "),
        ("desk_", win.EXPLORER, "В проводнике "),
        ("desk_", win.WINDOW, ""),
        ("desk_", win.GLOBAL, ""),
        ("player_", listening.COMMANDS, ""),
        ("pc_", utilities.METRICS, ""),
        ("clipboard_", utilities.CLIP, ""),
        ("files_", utilities.LISTS, ""),
    ):
        for key, spec in data.items():
            for phrase in (spec if isinstance(spec, str) else spec[0]).split("|"):
                yield prefix + key, scope + phrase
    for key, phrases in {
        "capture_clip": [
            "Скопируй экран в буфера",
            "Скопируй экран в буфер обмена",
            "Снимок экрана в буфер",
            "Снимок экрана в буфер обмена",
            "Сделай снимок экрана в буфер",
        ],
        "app": [
            "Открой дискорд",
            "Можешь открыть Дискорд",
            "Ну, запусти-ка, пожалуйста, Стим",
            "Открой-ка мне Блокнот",
            "Открой Книги",
            "Открой стим",
            "Открой Прогноз",
            "Запусти Стим",
        ],
        "apps_refresh": ["Обнови список программ", "Обнови каталог приложений"],
        "channel": [
            "Открой канал Димы Масленникова на YouTube",
            "Открой канал, но не включай видео",
        ],
        "video_by_date": ["Включи предыдущий", "Включи последний на этом канале"],
        "player_seek": [
            "Перемотай вперёд на 30 секунд",
            "Перемотай назад на десять секунд",
        ],
    }.items():
        for phrase in phrases:
            yield key, phrase
    for group in groups().values():
        for keys in group:
            for key in keys:
                if key != "app":
                    yield key, engine.skills[key].example


def report(engine):
    sections = groups()
    allowed = {key for section in sections.values() for keys in section for key in keys}
    seen = {}
    for key, phrase in examples(engine):
        if key not in allowed:
            continue
        phrase = phrase.lower().replace("ё", "е")
        match, _ = engine.match("Аки, " + phrase)
        if not match or match.name != key or (phrase in seen and seen[phrase] != key):
            raise AssertionError((key, phrase, match))
        seen[phrase] = key
    total = sum(map(len, sections.values()))
    lines = [
        "# Локальное управление Windows в AKI",
        "",
        f"Начиная с 0.1.8 выделено **{total} типов действий**. Число проверенных формулировок — **{len(seen)}**. Регистр, «ё» и слово активации не дают дополнительных вариантов. Распознавание живой речи и результат в конкретном окне требуют отдельной проверки на Windows 11.",
        "",
        "Подсчёт ведётся относительно f635baf. Автоматический запуск из каталога Windows считается один раз. Выбор номера, новое имя программы, ещё один монитор или другое направление привязки не увеличивают число типов. 54 страницы настроек и 11 системных инструментов объединены в одну строку, 8 известных папок в другую. Адресация прежних команд в конкретном браузере, выбор окна, вывод звука по имени, создание папки и переименование в Проводнике в число новых типов не входят.",
        "",
        "Таблица формируется командой `python -m checks.action_guide`. В AKI откройте «Голосовые команды». По двойному щелчку пример попадёт в поле ввода. Уровни 2 и 3 требуют местного подтверждения.",
        "",
        "| № | Область | Пример | Уровень | Проверено фраз |",
        "|---:|---|---|---:|---:|",
    ]
    n = 0
    for area, entries in sections.items():
        for keys in entries:
            n += 1
            example = (
                engine.skills[keys[0]].example if keys[0] != "app" else "Открой Книги"
            )
            count = sum(v in keys for v in seen.values())
            level = max(engine.skills[k].level for k in keys)
            lines.append(f"| {n} | {area} | {example} | {level} | {count} |")
    return "\n".join(lines) + "\n"


DOC = Path(__file__).resolve().parents[1] / "docs/ACTIONS-018.md"
if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        db = Store(Path(tmp))
        try:
            DOC.write_text(report(create(db)), encoding="utf-8")
        finally:
            db.close()
