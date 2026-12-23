"""Safety and regression tests for the local intent parser. No system actions."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from aki.assistant import create
from aki.speech import corrections as c
from aki.storage import Store
from aki import window_actions as wa
from checks.intent020 import measure


@pytest.fixture
def engine(tmp_path):
    with closing(Store(tmp_path)) as db:
        e = create(db, desktop=Mock(), confirm=Mock(return_value=False))
        e.ai = Mock(side_effect=AssertionError("unexpected model call"))
        e.desktop.site.return_value = e.desktop.app.return_value = "ok"
        yield e


def test_full_corpus(engine):
    result = measure(engine)
    assert result["total"] == result["correct"]
    assert result["arguments"] == result["exact"]
    assert not engine.desktop.mock_calls


@pytest.mark.parametrize(
    "phrase",
    [
        "Не открывай Discord",
        "Не закрывай Дискорд",
        "Аки, так, не открывай дисконт",
        "Аки, пожалуйста, не запускай Steam",
        "Можешь не закрывать Telegram?",
        "Не открывай Дискорд и запусти Steam",
    ],
)
def test_negatives(engine, phrase):
    c.save(engine.db, "открой дисконт", "открой Discord")
    engine.run(phrase, "voice")
    assert not engine.desktop.mock_calls
    engine.confirm.assert_not_called()


def test_close_single_named_window_only_with_confirmation(engine, monkeypatch):
    target = wa.Target(10, 11, "личное", "discord", "window")
    monkeypatch.setattr(wa, "visible", lambda: [target, target])
    monkeypatch.setattr(wa, "activate", Mock())
    engine.run("Закрой Дискорд", "voice")
    engine.confirm.assert_not_called()
    monkeypatch.setattr(wa, "visible", lambda: [target])
    assert "Отменено" in engine.run("Закрой Discord", "voice")
    engine.confirm.assert_called_once()
    assert engine.confirm.call_args.args[0] == 2
    wa.activate.assert_not_called()
    engine.confirm.return_value = True
    for origin in ("model", "phone"):
        assert "Недоступно" in engine.run("Закрой Дискорд", origin)
    engine.run("Закрой Дискорд", "voice")
    engine.desktop.keys.assert_called_once_with(18, 115)
    assert not any("личное" in body for _, body, *_ in engine.db.rows("event"))


@pytest.mark.parametrize(
    "phrase",
    [
        "Аки, открой дисконт",
        "Аки, открой Steam, нет, открой Дискорд",
        "Открой Стим точнее Дискорд",
    ],
)
def test_single_app_override_requires_consent(engine, phrase):
    c.save(engine.db, "Открой дисконт", "Открой Дискорд")
    assert engine.run(phrase, "voice") == "Отменено."
    assert not engine.desktop.mock_calls
    engine.confirm.return_value = True
    assert engine.run(phrase, "voice") == "ok"
    engine.desktop.app.assert_called_once_with("дискорд")


def test_no_global_substitutions(engine):
    c.save(engine.db, "Открой дисконт", "Открой Discord")
    engine.run("найди открой дисконт", "voice")
    engine.desktop.site.assert_called_once()
    engine.run("открой дисконт", "local")
    engine.desktop.app.assert_called_once_with("дисконт")
    engine.confirm.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        "Открой не Дискорд",
        "Открой файл и запусти Steam",
        "Открой cmd",
        "Закрой Discord",
        "Открой пароль",
        "Открой example.exe",
        "Открой C:/Users",
        "Отправь письмо",
        "Удали файл",
        "Открой Discord, запусти Steam",
    ],
)
def test_reject_unsafe_corrections(engine, invalid):
    with pytest.raises(ValueError):
        c.save(engine.db, "Открой дисконт", invalid)
    assert not c.entries(engine.db)


def test_edit_reject_cycles_conflicts_atomic_import(engine):
    db = engine.db
    c.save(db, "открой дисконт", "открой Discord")
    exported = c.export_json(db)
    with pytest.raises(ValueError):
        c.import_json(
            db, '[["запусти игру", "запусти Steam"], ["открой дисконт", "открой хром"]]'
        )
    with pytest.raises(ValueError):
        c.save(db, "открой discord", "открой хром")
    assert c.export_json(db) == exported
    c.save(db, "открой дисконт", "открой хром", replace=True)
    assert c.resolve(db, "Открой дисконт") == "открой хром"
    assert c.history(db)["открой дисконт"] == ["открой discord", "открой хром"]
    c.remove(db, "Открой дисконт")
    assert c.history(db) == {}
    assert c.entries(db) == {}
    c.import_json(db, exported)
    assert c.export_json(db) == exported
    c.reset(db)
    assert c.entries(db) == {}


def test_clarify_youtube_only_with_explicit_window(engine):
    engine.db.set("dialog_seconds", 8)
    engine.run("Открой YouTube", "voice")
    assert engine.run("Найди там музыку", "voice") == "Какую именно?"
    assert engine.run("Что-нибудь спокойное", "voice") == "ok"
    assert "youtube.com/results" in engine.desktop.site.call_args.args[0]
    assert engine.desktop.site.call_count == 2
    engine.run("Что-нибудь спокойное", "voice")
    assert engine.desktop.site.call_count == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Акиоткройдискорд", "аки открой дискорд"),
        ("Акикоторыйчас", "аки который час"),
        ("Акивключимузыку", "аки включи музыку"),
        ("Макиоткройдискорд", "Макиоткройдискорд"),
        ("Акиудалифайл", "Акиудалифайл"),
        ("Окейоткройдискорд", "Окейоткройдискорд"),
        ("Акиоткройдискорд нет", "Акиоткройдискорд нет"),
    ],
)
def test_joined_names(text, expected):
    assert c.split_wake(text) == expected
