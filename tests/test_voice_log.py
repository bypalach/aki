"""Offline event journal privacy, retention and desktop visibility."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from aki import diagnostics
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


def test_phrase_export_rechecks_the_filter_and_event_format(db):
    from aki.voice_log import phrase_rows

    db.set("voice_log", True)
    assert log_command(db, "Аки, который час?", "command")
    for record in (
        "Речь · команда · «пароль от банка»",
        "Речь · команда · «напечатай привет»",
        "Речь · фон · «усни»",
        "Речь · команда · «адрес на почте»",
        "Речь · имя · «тест»\nЛичное",
        "Речь · команда · «https://example.org»",
        "voice · app · готово",
        "Речь · команда · «цифры 123»",
    ):
        db.add("event", record)
    db.db.execute(
        "INSERT INTO items(kind,body,stamp) VALUES ('event','Речь · команда · «тест»','private')"
    )
    rows = phrase_rows(db)
    assert len(rows) == 1
    assert "Аки, который час?" in next(iter(rows.values()))


@pytest.mark.parametrize("choice", ["cancel", "save", "deleted", "exists"])
def test_only_explicitly_checked_phrases_reach_separate_file(
    db, qtbot, monkeypatch, tmp_path, choice
):
    from unittest.mock import Mock

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog, QFileDialog, QListWidget, QPushButton

    from aki.ui import Window

    db.set("voice_log", True)
    assert log_command(db, "Аки, который час?", "command")
    assert log_command(db, "Открой Дискорд", "manual")
    db.add("event", "PRIVATE")
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.navigate(12)
    dest = tmp_path / "chosen.txt"
    if choice == "exists":
        dest.write_text("old", encoding="utf-8")

    def select(dialog):
        listing = dialog.findChild(QListWidget)
        save = next(
            b for b in dialog.findChildren(QPushButton) if "выбранное" in b.text()
        )
        assert listing.count() == 2 and not save.isEnabled()
        assert all(listing.item(i).checkState() == Qt.Unchecked for i in range(2))
        assert "Дискорд" in listing.item(0).text()
        listing.item(0).setCheckState(Qt.Checked)
        assert save.isEnabled()
        return QDialog.Rejected if choice == "cancel" else QDialog.Accepted

    def target(*args):
        assert "AKI-phrases" in args[2]
        if choice == "deleted":
            db.remove("event")
        return str(dest), ""

    try:
        picker = Mock(side_effect=target)
        monkeypatch.setattr(QDialog, "exec", select)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
        w.export_phrases()
        if choice == "save":
            text = dest.read_text(encoding="utf-8-sig")
            assert "Открой Дискорд" in text and len(text.splitlines()) == 1
            assert "PRIVATE" not in text and "час" not in text
            assert "Дискорд" not in diagnostics.report(db)
        elif choice == "exists":
            assert dest.read_text(encoding="utf-8") == "old"
        else:
            assert not dest.exists()
            if choice == "cancel":
                picker.assert_not_called()
    finally:
        w.quit()
