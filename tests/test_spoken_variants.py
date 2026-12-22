"""Observed ASR variants must preserve the target, payload and local permissions."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from aki import media
from aki import window_actions as wa
from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def engine(tmp_path):
    with closing(Store(tmp_path)) as db:
        e = create(db, confirm=Mock(return_value=False), desktop=Mock())
        e.ai = None
        yield e
        assert not e.desktop.mock_calls


@pytest.mark.parametrize(
    "phrase,skill",
    [
        ("открой проводной сети", "place_network-ethernet"),
        ("в хроме обновить страницу", "browser_reload"),
        ("в кроме сбрось масштаба", "browser_zoom_default"),
        ("в кроме переключи полноэкранном режиме", "browser_fullscreen"),
        ("в кроме перейти на последнюю вкладку", "browser_last_tab"),
        ("восстановить свёрнутое окна", "desk_undo_minimize"),
        ("покажи открытые плеере", "player_players"),
        ("насколько хватит батареи", "pc_remaining"),
        ("покажи активное сетевые адаптеры", "pc_interfaces"),
    ],
)
def test_scoped_aliases(engine, phrase, skill):
    matched, _ = engine.match("Аки, " + phrase)
    assert matched is engine.skills[skill]
    assert engine.match("Аки, не " + phrase)[0] is None


@pytest.mark.parametrize(
    "phrase,skill,level",
    [
        ("нажмите клавишу следующий трек", "media_key", 2),
        ("нажми клавишу предыдущий трек", "media_key", 2),
        ("сколько слов файле план", "file_words", 3),
        ("посчитай слова файле план", "file_words", 3),
        ("объединить строки в буфере", "clipboard_join", 3),
        ("переведи буфер в верхние регистры", "clipboard_upper", 3),
        ("переведи буфер в нижний регистры", "clipboard_lower", 3),
        ("убери лишней пробелов буфере", "clipboard_spaces", 3),
    ],
)
def test_permissions(engine, phrase, skill, level):
    matched, match = engine.match(phrase)
    assert matched is engine.skills[skill]
    if skill == "file_words":
        assert match[1] == "план"
    assert engine.run("Аки, " + phrase, "voice") == "Отменено."
    engine.confirm.assert_called_once_with(level, phrase)


@pytest.mark.parametrize(
    "phrase,args",
    [
        ("скорость воспроизведения 1,5", ("speed", 1.5)),
        ("скорость воспроизведения 1.5", ("speed", 1.5)),
        ("перемотай вперёд на десять секунд то", ("seek", 10)),
        ("перемотай назад на 20 секунд-то", ("seek", -20)),
    ],
)
def test_exact_media_arguments(engine, monkeypatch, phrase, args):
    call = Mock(return_value="ok")
    monkeypatch.setattr(media, "session_command", call)
    assert engine.run("Аки, " + phrase, "voice") == "ok"
    call.assert_called_once_with(*args)
    assert engine.match("скорость воспроизведения 105")[0] is None


def test_no_implicit_window_or_target_guess(engine, monkeypatch):
    chrome = wa.Target(1, 2, "Тест", "chrome", "Chrome_WidgetWin_1")
    monkeypatch.setattr(wa, "visible", lambda: [chrome])
    assert "не найдено" in engine.run("Аки, в Edge обновить страницу", "voice")
    assert "не поддерживается" in engine.run("Аки, в игре сбрось масштаба", "voice")
    engine.confirm.assert_not_called()
    assert "Отменено" in engine.run("Аки, в хроме обновить страницу", "voice")
    engine.confirm.assert_called_once()
    for phrase in (
        "открой настройки его себе",
        "открой службы винтов",
        "при окно сверху",
    ):
        skill, _ = engine.match(phrase)
        assert not skill or skill.name == "app"


@pytest.mark.parametrize("fragment", ["фойе", "фоли"])
def test_ambiguous_file_request_is_not_arithmetic(engine, fragment):
    phrase = "посчитай слова " + fragment + " план точка текст"
    assert engine.match(phrase)[0] is None
    assert "Уточните команду" in engine.run(phrase, "voice")
    engine.confirm.assert_not_called()
    assert engine.run("посчитай пять плюс три", "voice") == "8"
