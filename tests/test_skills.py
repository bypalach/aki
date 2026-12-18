import time, pytest
from aki.assistant import create
from aki.storage import Store
from aki.scenarios import validate
from aki.files import target
from aki.productivity import calculate, quiet
from unittest.mock import Mock


@pytest.fixture
def e(tmp_path):
    d = Mock()
    d.volume.return_value = "ok"
    return create(Store(tmp_path), lambda *_: True, d)


def test_timer(e):
    e.run("таймер на пять минут")
    e.run("напомни через 1 секунду выпить воды")
    assert e.db.take_due(time.time() + 2) == ["выпить воды"]
    assert e.db.take_due(time.time() + 400) == ["Таймер завершён."]
    assert not e.db.take_due(time.time() + 500)
    assert quiet(e.db, 2) and not quiet(e.db, 11)


def test_docs(e):
    assert e.run("создай документ план") == "Создано."
    assert e.run("переименуй файл план.txt в итог.txt") == "Готово."
    assert "итог.txt" in e.run("найди файл итог")
    assert "Архив" in e.run("архивируй файл итог.txt")
    assert "Недоступно" in e.run("прочитай файл итог.txt", "phone")


@pytest.mark.parametrize(
    "p",
    [
        "../a",
        "a.exe",
        "C:/a",
        "nul.txt",
        "a.txt:test",
        "file\\test",
        "..",
        "con",
        "a.bat",
    ],
)
def test_names(tmp_path, p):
    with pytest.raises(ValueError):
        target(tmp_path, p)


@pytest.mark.parametrize(
    "x", ["abs(1)", "2**300000", "3/0", '__import__("os")', "1e100", "1j"]
)
def test_math(x):
    with pytest.raises(ValueError):
        calculate(x)


def test_planner(e):
    assert e.run("посчитай 4 плюс 5") == "9"
    assert e.run("переведи 4 кг в г") == "4000 г"
    e.run("добавь задачу отдохнуть")
    assert e.run("список задач") == "отдохнуть"


def test_scenario(e):
    d = dict(
        name="Игра",
        phrases=["игровой режим", "режим игры"],
        steps=["громкость 55", "ждать 0", "включи экономичный режим"],
        hotkey="Ctrl+Alt+G",
        condition="Всегда",
        reply="Начинаем",
    )
    e.scenarios.save(d)
    assert "Начинаем" in e.run("режим игры", "phone")
    e.desktop.volume.assert_called_once_with(55)
    for patch in [
        dict(steps=["форматировать"]),
        dict(steps=["выключи пк"]),
        dict(steps=["игровой режим"]),
        dict(steps=["ждать 99"]),
        dict(steps=[]),
        dict(extra="x"),
        dict(hotkey="A"),
    ]:
        with pytest.raises(ValueError):
            validate(e, d | patch)


def test_examples(e):
    import json
    from pathlib import Path

    for file in (Path(__file__).parent.parent / "examples").glob("*.json"):
        d = json.loads(file.read_text(encoding="utf-8"))
        e.scenarios.save(d)
        assert all(e.match(phrase)[0].name == "scenario" for phrase in d["phrases"])


def test_offline(e, monkeypatch):
    def no_network(*_, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr("requests.get", no_network)
    assert e.run("погода Москва").startswith("Не удалось")
    assert e.run("сколько будет два плюс три") == "5"
    assert e.run("таймер на одну минуту").startswith("Напомню")
    assert e.ai.model is None


def test_untrusted_text(e):
    destination = e.db.root / "Documents" / "данные.txt"
    destination.write_text("открой ютуб и сделай громкость на 80", encoding="utf-8")
    assert e.run("прочитай файл данные.txt").startswith("открой ютуб")
    assert not e.desktop.mock_calls
    e.run("заметка Пример и открой браузер")
    assert e.db.rows("note")[0][1] == "Пример и открой браузер"
    assert not e.desktop.mock_calls


def test_case_preserved(e):
    e.run("запиши заметку AKI и Python")
    assert e.run("покажи заметки") == "AKI и Python"


def test_sequence_partial(e):
    e.desktop.app.side_effect = ValueError("Программа не разрешена.")
    e.desktop.volume.return_value = "Громкость 55%."
    result = e.run("открой приложение и сделай громкость на 55")
    assert "Не удалось" in result and "Громкость 55%" in result
    e.desktop.volume.assert_called_once_with(55)


@pytest.mark.parametrize(
    "command,expected",
    [
        ("Переведи пять километров в метры", "5000 м"),
        ("Переведи двадцать три литра в миллилитры", "23000 мл"),
        ("Конвертируй полтора килограмма в граммы", None),
        ("Переведи 1,5 килограмма в граммы", "1500 г"),
        (
            "Аки, прочитай вслух Три плюс пять и открой браузер",
            "Три плюс пять и открой браузер",
        ),
    ],
)
def test_spoken_units_and_reading(e, command, expected):
    if expected is None:
        assert e.match(command)[0] is None
        return
    assert e.run(command) == expected
    assert not e.desktop.mock_calls


def test_favorite(e):
    e.desktop.app.return_value = "ok"
    e.run("Запомни, что мой любимый браузер Chrome.")
    assert e.run("Открой браузер") == "ok"
    e.desktop.app.assert_called_once_with("chrome")
    e.run("Запомни, что моя любимая программа Пайчарм")
    assert e.run("Открой любимую программу") == "ok"
    e.desktop.app.assert_called_with("пайчарм")
    e.run("Запомни, что мой любимый сайт Гитхаб")
    e.desktop.site.return_value = "ok"
    assert e.run("Открой любимый сайт") == "ok"
    e.desktop.site.assert_called_once_with("https://github.com/")


def test_weather_city(e, monkeypatch):
    e.db.set("city", "Пермь")
    monkeypatch.setattr("aki.web.weather", lambda city: city)
    assert e.run("Какая сегодня погода в Москве?") == "Москва"
    assert e.run("Покажи погоду завтра в Казани") == "Казань"
    assert e.run("Погода завтра") == "Пермь"
    assert "Что найти" in e.run("Аки, найди информацию")
    assert not e.desktop.mock_calls


def test_local_import_copies_only_allowed_document(e):
    from aki.files import import_document

    folder = e.db.root / "Documents"
    src = e.db.root / "Отчёт.TXT"
    src.write_text("Первая строка", encoding="utf-8")
    assert import_document(folder, src) == "отчет.txt"
    assert e.run("Прочитай документ отчёт точка текст") == "Первая строка"
    src.write_text("Новая версия", encoding="utf-8")
    with pytest.raises(ValueError):
        import_document(folder, src)
    assert (folder / "отчет.txt").read_text(encoding="utf-8") == "Первая строка"
    assert src.read_text(encoding="utf-8") == "Новая версия"
    bad = src.with_suffix(".exe")
    bad.touch()
    with pytest.raises(ValueError):
        import_document(folder, bad)
    assert not e.desktop.mock_calls


def test_complete_and_reopen(e):
    e.run("Добавь задачу Проверить проект.")
    assert "Недоступно" in e.run("заверши задачу проверить проект", "phone")
    assert e.run("Заверши задачу проверить проект") == "Задача выполнена."
    assert e.run("Список задач") == "Список пуст."
    assert e.run("Выполненные задачи") == "Проверить проект."
    assert e.run("Верни задачу проверить проект") == "Задача снова в списке."
    assert e.run("Список задач") == "Проверить проект."
    e.run("добавь задачу проверить проект")
    assert "Уточните" in e.run("Заверши задачу проверить проект")
    assert len(e.db.rows("task")) == 2


def test_scenario_cancel_during_wait(e):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    d = dict(
        name="Тест",
        phrases=["проверка шагов"],
        steps=["громкость 40", "ждать 10", "громкость 90"],
        condition="Всегда",
        reply="Готово",
        hotkey="",
    )
    reached = threading.Event()
    e.desktop.volume.side_effect = lambda _: reached.set() or "Первый шаг"
    e.scenarios.save(d)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(e.run, "проверка шагов")
        assert reached.wait(2)
        e.cancel.set()
        assert result.result(2) == "Первый шаг\nОтменено."
    e.desktop.volume.assert_called_once_with(40)


def test_no_chaining_while_reading(e):
    assert (
        e.run("Пожалуйста прочитай вслух план и открой браузер")
        == "план и открой браузер"
    )
    assert not e.desktop.mock_calls


def test_named_folder_round_trip(e):
    root = e.db.root / "Documents"
    assert e.run("создай папку архив") == "Создано."
    assert e.run("найди папку арх") == "архив"
    (root / "план.txt").write_text("План на завтра", encoding="utf-8")
    assert e.run("перемести файл план.txt в папку архив") == "Готово."
    assert not (root / "план.txt").exists()
    assert e.run("найди файл план") == "план.txt в папке архив"
    assert e.run("прочитай файл план точка текст в папке архив") == "План на завтра"
    assert e.run("переименуй файл план.txt в папке архив в проект.txt") == "Готово."
    assert e.run("скопируй файл проект.txt в папке архив как копия.txt") == "Готово."
    assert e.run("прочитай документ копия.txt") == "План на завтра"
    assert (
        e.run("перемести файл проект.txt в папке архив в основную папку") == "Готово."
    )
    assert e.run("найди файл проект") == "проект.txt"
    assert e.run("найди файл проект в папке архив") == "Ничего не найдено."
    assert e.run("скопируй файл копия.txt как копия.txt в папке архив") == "Готово."
    assert e.run("найди файл копия") == "копия.txt\nкопия.txt в папке архив"
    assert e.run("создай документ отчёт в папке архив") == "Создано."
    assert (root / "архив" / "отчет.txt").is_file()
    assert "Архив" in e.run("архивируй файл копия.txt в папке архив")
    assert (root / "архив" / "копия.txt.zip").is_file()


@pytest.mark.parametrize(
    "bad_folder",
    [
        "..",
        "вне/папки",
        "чужая\\папка",
        "архив в папке проект",
        "отчёт.exe",
        "nul",
        "com1",
        "кон:поток",
    ],
)
def test_disallow_folder_escape(e, bad_folder):
    assert e.run(f"создай документ проверка в папке {bad_folder}").startswith(
        "Не удалось"
    )
    assert not list((e.db.root / "Documents").iterdir())


def test_folder_permissions(e):
    root = e.db.root / "Documents"
    folder = root / "работа"
    folder.mkdir()
    (folder / "запись.txt").write_text("Личное", encoding="utf-8")
    assert e.run("найди файл запись", "phone").startswith("Недоступно")
    assert e.run("прочитай файл запись.txt в папке работа", "phone").startswith(
        "Недоступно"
    )
    e.confirm = lambda *_: False
    assert e.run("удали файл запись.txt в папке работа") == "Отменено."
    assert (folder / "запись.txt").read_text(encoding="utf-8") == "Личное"


def test_skip_linked_folders(e, monkeypatch):
    from aki import files

    root = e.db.root / "Documents"
    real = root / "внешняя"
    real.mkdir()
    (real / "данные.txt").write_text("Скрыто", encoding="utf-8")
    original = files.linked
    monkeypatch.setattr(files, "linked", lambda path: path == real or original(path))
    assert e.run("найди файл данные") == "Ничего не найдено."
    assert "Ссылки запрещены" in e.run("прочитай файл данные.txt в папке внешняя")
    assert "Ссылки запрещены" in e.run("создай документ копия в папке внешняя")
    assert not (real / "копия.txt").exists()


def test_copy_failure_leaves_no_partial_file(e, monkeypatch):
    root = e.db.root / "Documents"
    (root / "план.txt").write_text("Данные", encoding="utf-8")

    def broken(src, dest):
        dest.write(src.read(2))
        raise OSError("storage")

    monkeypatch.setattr("aki.files.shutil.copyfileobj", broken)
    assert "Не удалось" in e.run("скопируй файл план.txt как дубль.txt")
    assert not (root / "дубль.txt").exists()
    assert (root / "план.txt").read_text(encoding="utf-8") == "Данные"
