"""A recognized local request must not silently fall into web search or app launch."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from aki import window_actions as windows
from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def engine(tmp_path):
    with closing(Store(tmp_path)) as db:
        e = create(db, confirm=Mock(return_value=False), desktop=Mock())
        e.desktop.site.return_value = "Открыт сайт"
        e.desktop.app.return_value = "Открыта программа"
        e.ai = Mock(side_effect=AssertionError("Unexpected Qwen"))
        yield e
        e.ai.assert_not_called()


@pytest.mark.parametrize("source", ["local", "voice"])
@pytest.mark.parametrize(
    "name", ["беспроводный дисплей", "без проводный дисплей", "беспроводной дисплей"]
)
def test_wireless_display_is_local_and_requires_confirmation(engine, source, name):
    request = "найди " + name
    assert engine.run(request, source) == "Отменено."
    engine.confirm.assert_called_once_with(2, request)
    assert not engine.desktop.mock_calls
    engine.confirm.return_value = True
    assert "Windows" in engine.run(request, source)
    engine.desktop.keys.assert_called_once_with(windows.WIN, 75)
    engine.desktop.site.assert_not_called()
    assert engine.match("не " + request)[0] is None


@pytest.mark.parametrize(
    "text",
    [
        "найди в интернете беспроводный дисплей",
        "найди беспроводный дисплей для телевизора",
        "найди информацию о беспроводном дисплее",
    ],
)
def test_explicit_or_longer_search_remains_a_search(engine, text):
    assert engine.match(text)[0].name == "search"
    engine.run(text, "voice")
    engine.desktop.site.assert_called_once()
    engine.desktop.keys.assert_not_called()


@pytest.mark.parametrize(
    "text,key",
    [
        ("открой панелью эмоции", "desk_emojis"),
        ("открой панель эмоции", "desk_emojis"),
        ("открой быстро и настройки", "desk_quick"),
    ],
)
def test_spoken_menu_variants_only_change_an_entire_command(
    engine, monkeypatch, text, key
):
    assert engine.split_sequence(text, "local") == [text]
    parts = engine.split_sequence(text, "voice")
    assert len(parts) == 1 and engine.match(parts[0])[0].name == key
    for prefix in ("не ", "напечатай ", "найди ", "запомни ", "открой канал "):
        assert engine.split_sequence(prefix + text, "voice") == [prefix + text]
    target = windows.Target(77, 101, "Проверка", "notepad", "Notepad")
    monkeypatch.setattr(windows, "visible", lambda: [target])
    monkeypatch.setattr(windows.control, "target_window", lambda: (77, target.title))
    monkeypatch.setattr(windows, "activate", Mock())
    assert engine.run(text, "voice") == "Отменено."
    assert engine.confirm.call_args.args[0] == 2
    windows.activate.assert_not_called()
    assert not engine.desktop.mock_calls
    engine.confirm.return_value = True
    engine.run(text, "voice")
    if key == "desk_emojis":
        windows.activate.assert_called_once_with(target)
        engine.desktop.keys.assert_called_once_with(windows.WIN, 190)
    else:
        windows.activate.assert_not_called()
        engine.desktop.keys.assert_called_once_with(windows.WIN, 65)
    engine.desktop.app.assert_not_called()
    engine.desktop.site.assert_not_called()


@pytest.mark.parametrize(
    "phrase",
    ["включи последний ролик стонала наука", "открой предыдущее видео с каала тест"],
)
def test_unclear_spoken_channel_never_launches_an_application(engine, phrase):
    assert "Уточните" in engine.run(phrase, "voice")
    assert not engine.desktop.mock_calls
    assert (
        engine.match("включи последний ролик с канала Наука")[0].name == "video_by_date"
    )
    assert engine.match("открой видео")[0].name == "app"
