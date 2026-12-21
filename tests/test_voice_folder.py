"""Vosk can hear the unstressed ending of «в папке» as «в папки»."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from aki.assistant import create
from aki.files import voice_read_path
from aki.storage import Store

SPOKEN = "план точка текст в папки архив"


def test_voice_read_confirms_resolved_file_before_access(tmp_path, monkeypatch):
    consent = Mock(return_value=False)
    with closing(Store(tmp_path)) as db:
        engine = create(db, desktop=Mock(), confirm=consent)
        folder = db.root / "Documents" / "архив"
        folder.mkdir()
        plan = folder / "план.txt"
        plan.write_text("Данные", encoding="utf-8")
        read = Mock(return_value="Данные")
        monkeypatch.setattr("aki.files.read_document", read)
        command = "прочитай файл " + SPOKEN
        assert "Отменено" in engine.run(command, "voice")
        consent.assert_called_once_with(3, "Прочитать файл «план.txt» в папке «архив»")
        read.assert_not_called()
        consent.return_value = True
        assert engine.run(command, "voice") == "Данные"
        read.assert_called_once_with(plan, engine.cancel)
        assert engine.run(command, "local") != "Данные"
        assert (
            engine.run("прочитай файл план точка текст в папки нет", "voice")
            != "Данные"
        )
        assert (
            engine.run("прочитай файл план точка текст в папки ..", "voice") != "Данные"
        )
        assert read.call_count == 1


@pytest.mark.parametrize("action", ["открой", "архивируй", "проанализируй"])
def test_no_rewrite_for_other_file_actions(tmp_path, action):
    with closing(Store(tmp_path)) as db:
        engine = create(db, desktop=Mock())
        engine.origin = "voice"
        command = action + " файл " + SPOKEN
        skill, match = engine.match(command)
        assert skill.prepare(match) == (command, (action, SPOKEN))


def test_no_guessing_names_or_nested_folders():
    for name in ("итог точка ворот", "отчёт", "план.txt"):
        value = name + " в папки архив"
        assert voice_read_path(value) == value
    for tail in (" в папке два", " в папки два"):
        with pytest.raises(ValueError):
            voice_read_path(SPOKEN + tail)
