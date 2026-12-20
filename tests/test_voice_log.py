"""Offline event journal privacy, retention and desktop visibility."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from aki.storage import Store
from aki.voice_log import log_command


@pytest.fixture
def db(tmp_path):
    with closing(Store(tmp_path)) as store:
        yield store


def test_default_off_explicit_opt_in_and_reopen(tmp_path):
    text = "Аки, открой диспечер задач"
    with closing(Store(tmp_path)) as store:
        assert not log_command(store, text, "command")
        store.set("voice_log", "true")
        assert not log_command(store, text, "command")
        store.set("voice_log", True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(log_command, store, text, "command").result(timeout=2)
    with closing(Store(tmp_path)) as store:
        assert store.get("voice_log") is True
        assert log_command(store, "открой де с карты", "unknown")
        store.set("voice_log", False)
        assert not log_command(store, "переключись на Discord", "command")
        assert [row[1] for row in store.rows("event")] == [
            "Речь · уточнение · «открой де с карты»",
            f"Речь · команда · «{text}»",
        ]
        assert not store.rows("memory")
    assert not log_command(store, text, "command")


@pytest.mark.parametrize(
    "phrase",
    [
        "Аки, запиши заметку новый заказ",
        "открой дискорд и напечатай личное",
        "Аки, усни и запомни имя человека",
        "отправь сообщение другу привет",
        "скопируй в буфер текст",
        "добавь задачу оплатить покупку",
        "напомни купить хлеб",
        "Найди видео о встрече",
        "открой файл Доклад",
        "Токен API",
        "пароль от банка",
        "my password",
        "ключ доступа",
        "код из смс",
        "один два три четыре",
        "0123",
        "моя почта",
        "тест@example.org",
        "http://example.org",
        "Аки,\nусни",
        "Аки\u202eусни",
        "а" * 161,
        "",
        "  ",
        {"text": "Аки", "spk": [0.1]},
        b"audio",
    ],
)
def test_payloads_and_non_text_never_stored(db, phrase):
    db.set("voice_log", True)
    assert not log_command(db, phrase, "command")
    assert not db.rows("event")


@pytest.mark.parametrize(
    "state",
    [
        "mismatch",
        "profile",
        "probe",
        "enroll",
        "draft",
        "background",
        "error text",
        None,
    ],
)
def test_only_addressed_commands(db, state):
    db.set("voice_log", True)
    assert not log_command(db, "Аки, открой Дискорд", state)
    assert not db.rows("event")


def test_bounded_with_other_events(db):
    db.set("voice_log", True)
    db.add("event", "old")
    for _ in range(1000):
        db.add("event", "test")
    assert log_command(db, "Который щас?", "confidence")
    rows = db.rows("event")
    assert len(rows) == 1000 and "Который щас?" in rows[0][1]


def test_main_window_journal_and_delete(db, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from aki.ui import Window

    db.set("voice_log", True)
    assert log_command(db, "переключись на дискорд", "manual")
    window = Window(db, boot=False)
    qtbot.addWidget(window)
    window.navigate(12)
    assert "переключись на дискорд" in window.events.item(0).text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Yes)
    window.clear_kind("event")
    assert not db.rows("event") and window.events.count() == 0
    window.quit()
