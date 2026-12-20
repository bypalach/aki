"""Check routing before a command can perform a system action."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from aki.assistant import create
from aki.core import activate
from aki.storage import Store


def test_each_registry_example_reaches_own_handler_offline(tmp_path, monkeypatch):
    def offline(*_args, **_kw):
        raise AssertionError("Network during local routing")

    monkeypatch.setattr("socket.getaddrinfo", offline)
    monkeypatch.setattr("socket.socket.connect", offline)
    with closing(Store(tmp_path)) as db:
        e = create(db, desktop=Mock())
        e.ai = None
        for key, skill in e.skills.items():
            phrase = "Аки, " + activate(skill.example, True)
            parts = e.split_sequence(activate(phrase), "voice")
            assert len(parts) == 1
            matched, _ = e.match(parts[0])
            assert matched is skill, (key, phrase)
        assert not e.desktop.mock_calls


@pytest.mark.parametrize(
    "text",
    [
        "скопируй экран в буфера",
        "скопируй экран в буфер обмена",
        "снимок экрана в буфер обмена",
        "сделай снимок экрана в буфер",
    ],
)
def test_screenshot_cannot_be_a_file_operation(tmp_path, text):
    with closing(Store(tmp_path)) as db:
        e = create(db, confirm=Mock(return_value=False), desktop=Mock())
        e.capture_screen = Mock()
        assert e.match(text)[0].name == "capture_clip"
        assert e.run("Аки, " + text, "voice") == "Отменено."
        e.confirm.assert_called_once_with(3, text)
        e.capture_screen.assert_not_called()
        assert e.match("скопируй файл экран в буфера")[0].name == "move"
        assert e.match("скопируй экран в буфере")[0] is None
        assert e.match("не скопируй экран в буфера")[0] is None


def test_explorer_inflection_does_not_replace_browser_context(tmp_path):
    with closing(Store(tmp_path)) as db:
        e = create(db, desktop=Mock())
        assert e.match("В проводники обнови содержимое папки")[0].name == "desk_refresh"
        assert e.match("В проводнике выдели путь к папки")[0].name == "desk_folder_path"
        assert (
            e.match("В проводнике начни поиск в папки")[0].name == "desk_folder_search"
        )
        assert e.match("Открой новую вкладку")[0].name == "keys"
        assert e.match("В Хроме открой новую вкладку")[0].name == "browser_new_tab"
        assert e.match("В открой новую вкладку")[0] is None
        for phrase in (
            "Переключись, пожалуйста, на Дискорд",
            "Переключи меня на Дискорд",
            "Можешь переключиться на Дискорд",
        ):
            skill, match = e.match(phrase)
            assert skill.name == "desk_switch" and match[1] == "дискорд"
