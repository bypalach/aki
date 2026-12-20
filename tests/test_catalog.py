from unittest.mock import Mock

import pytest

from aki import catalog, windows
from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def engine(tmp_path, monkeypatch):
    store = Store(tmp_path)
    e = create(store)
    e.ai = lambda query: pytest.fail("Unexpected LLM")
    monkeypatch.setattr(
        windows,
        "scan",
        lambda: {
            "discord": "a.lnk",
            "steam": "steam.lnk",
            "прогноз": "b.lnk",
            "прогноз · 2": "c.lnk",
            "google chrome": "chrome.lnk",
            "игра теннис": "d.lnk",
            "книги": "f.lnk",
        },
    )
    e.catalog.launch = Mock(return_value="открыто")
    yield e
    store.close()


@pytest.mark.parametrize(
    "spoken,target",
    [
        ("Дискорд", "a.lnk"),
        ("Discord", "a.lnk"),
        ("дис корд", "a.lnk"),
        ("стим", "steam.lnk"),
        ("хром", "chrome.lnk"),
        ("Книги", "f.lnk"),
    ],
)
def test_by_name_no_llm(engine, spoken, target):
    assert engine.run("Аки, открой " + spoken, "voice") == "открыто"
    assert engine.catalog.launch.call_args.args[0].path == target


def test_collision_and_choice(engine):
    assert "2. прогноз" in engine.run("запусти прогноз", "voice")
    engine.catalog.launch.assert_not_called()
    engine.run("Выбери второй", "voice")
    assert engine.catalog.launch.call_args.args[0].path == "c.lnk"
    assert "Нет активного" in engine.run("Выбери второй", "voice")
    assert "Уточните" in engine.run("открой теннис")
    engine.run("Выбери номер один", "voice")
    assert engine.catalog.launch.call_count == 1


def test_refresh_clears_pending(engine, monkeypatch):
    engine.run("открой прогноз")
    monkeypatch.setattr(windows, "scan", lambda: {"тетрис": "new.lnk"})
    assert "Найдено 1" in engine.run("Обнови каталог приложений")
    engine.run("Выбери второй")
    engine.catalog.launch.assert_not_called()
    assert "открыто" in engine.run("Открой тетрис")


def test_missing_remote_expiry_and_partial(engine, monkeypatch):
    engine.ai = None
    assert "не найдена" in engine.run(r"открой C:\temp\test.exe")
    assert "не найдена" in engine.run("открой cmd.exe /c calc")
    monkeypatch.setattr(windows, "windows", lambda: None)
    assert "Не удалось" in engine.run("открой discord", "phone")
    assert "Недоступно" in engine.run("обнови список программ", "phone")
    assert "пропущены" in engine.run("Открой другое, запусти стим")
    engine.run("открой прогноз")
    monkeypatch.setattr(catalog, "monotonic", lambda: 1e30)
    engine.run("выбери номер два")
    engine.catalog.launch.assert_not_called()


def test_index_keeps_collisions(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("ProgramData", raising=False)
    root = tmp_path / "Microsoft/Windows/Start Menu/Programs"
    root.mkdir(parents=True)
    (root / "Новости.lnk").touch()
    monkeypatch.setattr(
        windows,
        "query",
        lambda k: [
            {"Name": "Новости", "AppID": "Local.News_8wekyb3d8bbwe!App"},
            {"Name": "Новости", "AppID": "bad; cmd.exe"},
        ],
    )
    monkeypatch.setattr(catalog, "app_paths", lambda: [("новости", "other.exe")])
    assert len(windows.scan()) == 3


def test_uncertain_asr_does_not_autostart(engine):
    assert "Уточните" in engine.run("Аки, открой де с карты", "voice")
    engine.catalog.launch.assert_not_called()
    assert "открыто" in engine.run("Выбери первый", "voice")


def test_scenario_still_requires_explicit_program_permission(engine, monkeypatch):
    monkeypatch.setattr(windows, "windows", lambda: None)
    assert "Не удалось" in engine.single("запусти стим", "local", 1)
    engine.catalog.launch.assert_not_called()
