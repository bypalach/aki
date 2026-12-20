"""Audit examples against the assembled engine on every build."""

import ctypes
from unittest.mock import Mock
import pytest

from aki.assistant import create
from aki.keyboard import Input, chord
from aki.storage import Store
from checks.action_guide import DOC, groups, report


def test_reference_is_current(tmp_path):
    db = Store(tmp_path)
    try:
        engine = create(db)
        engine.ai = None
        identifiers = [
            k for section in groups().values() for keys in section for k in keys
        ]
        assert len(set(identifiers)) == len(identifiers)
        assert report(engine) == DOC.read_text(encoding="utf-8")
    finally:
        db.close()


def test_keys_are_atomic_and_have_expected_layout():
    api = Mock()
    api.GetAsyncKeyState.return_value = 0
    api.SendInput.return_value = 6
    chord((91, 16, 39), api)
    count, batch, width = api.SendInput.call_args.args
    assert count == 6 and width == ctypes.sizeof(Input) == 40
    assert [v.data.key.vk for v in batch] == [91, 16, 39, 39, 16, 91]
    assert [v.data.key.flags for v in batch] == [1, 0, 1, 3, 2, 3]
    assert all(v.kind == 1 for v in batch)
    api.GetAsyncKeyState.return_value = 0x8000
    with pytest.raises(ValueError, match="Отпустите"):
        chord((17, 84), api)
    assert api.SendInput.call_count == 1
    api.GetAsyncKeyState.return_value = 0
    api.SendInput.side_effect = [1, 1]
    with pytest.raises(ValueError, match="не приняла"):
        chord((17, 84), api)
    assert api.SendInput.call_args.args[1][0].data.key.vk == 17
    assert api.SendInput.call_args.args[1][0].data.key.flags == 2


def test_command_filter_and_clear_context(qtbot, tmp_path):
    from aki.ui import Window

    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.navigate(2)
    w.command_filter.setText("монитор окно")
    w.refresh()
    shown = [
        w.commands.item(i).text()
        for i in range(w.commands.count())
        if not w.commands.item(i).isHidden()
    ]
    assert "Перенеси окно на другой монитор" in shown
    assert len(shown) < 6
    w.command_filter.clear()
    assert not any(w.commands.item(i).isHidden() for i in range(w.commands.count()))
    w.engine.context = "youtube"
    w.clear_context()
    assert not w.engine.context
    w.close()
