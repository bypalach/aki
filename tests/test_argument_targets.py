"""Synthetic argument audit must not activate devices, read files, or invoke skills."""

from contextlib import closing
from unittest.mock import Mock

import numpy as np
import pytest

from aki.assistant import create
from aki.core import Clarify
from aki.profile import Profile
from aki.storage import Store
from checks.argument_targets import (
    CASES,
    DEVICES,
    Endpoint,
    argument,
    assess,
    check,
    classify,
)

GOALS = {case.label: case for case in CASES}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    with closing(Store(tmp_path)) as db:
        engine = create(db, desktop=Mock())
        engine.ai = None
        forbidden = Mock(
            side_effect=AssertionError("No execution in the argument audit")
        )
        monkeypatch.setattr(engine, "run", forbidden)
        monkeypatch.setattr("aki.listening.endpoint", forbidden)
        monkeypatch.setattr("aki.files.locate", forbidden)
        yield engine
        assert not engine.desktop.mock_calls
        forbidden.assert_not_called()


def test_registry_check_is_offline_and_uses_pure_parsers(monkeypatch):
    forbidden = Mock(side_effect=AssertionError("Should not use devices or models"))
    monkeypatch.setattr("checks.argument_targets.Voice", forbidden)
    monkeypatch.setattr("aki.listening.endpoint", forbidden)
    monkeypatch.setattr("aki.files.locate", forbidden)
    positive, controls = check()
    assert positive == {"matched": 9}
    assert controls == {"no_name": 2, "unknown": 1}
    forbidden.assert_not_called()


@pytest.mark.parametrize(
    "label,command,expected",
    [
        ("phones", "переключи звук на динамики", "wrong_argument"),
        ("phones", "переключи звук на монитор", "unresolved"),
        ("windows", "переключи звук на устройство 2", "matched"),
        ("windows", "переключи звук на устройства два", "matched"),
        ("windows", "переключи звук на устройства 2", "matched"),
        ("windows", "переключи звук на устройства три", "unresolved"),
        ("read", "прочитай файл план точка текст в папки архив", "matched"),
        ("windows", "переключи звук на устройство 1", "wrong_argument"),
        ("windows", "переключи звук на устройство 0", "unresolved"),
        ("windows", "переключи звук на устройство девять", "unresolved"),
        ("windows", "вывод голоса два", "wrong_handler"),
        ("silero", "вывод голоса 0", "matched"),
        ("volume", "громкость 42%", "matched"),
        ("volume", "громкость на сорок процентов", "wrong_argument"),
        ("volume", "громкость 101", "unresolved"),
        ("volume", "громкость 42 и открой блокнот", "chain"),
        ("volume", "яркость 42", "wrong_handler"),
        ("size", "размер файла план.txt", "matched"),
        ("size", "размер файла план точка пдф", "wrong_argument"),
        ("read", "открой файл план.txt в папке архив", "wrong_argument"),
        ("read", "прочитай файл итог.txt в папке архив", "wrong_argument"),
        ("read", "прочитай файл план.txt в папке проекты", "wrong_argument"),
    ],
)
def test_compare_handler_and_argument_separately(engine, label, command, expected):
    assert classify(engine, command, GOALS[label]) == expected


def test_ambiguous_name_is_not_the_first_device(engine):
    skill, match = engine.match("переключи звук на наушники")
    with pytest.raises(Clarify):
        argument(skill.name, match, (*DEVICES, Endpoint("second", "Headset")))


def test_second_pass_requires_owner_and_cannot_change_number(engine):
    owner, stranger = np.eye(256, dtype="f")[:2]
    profile = Profile(engine.db)
    profile.load = lambda: owner
    case = GOALS["volume"]
    result = {
        "text": case.phrase,
        "result": [{"conf": 0.25}],
        "spk": owner,
        "spk_frames": 120,
    }
    read = Mock(return_value="Аки, громкость на 42 процента")
    assert assess(engine, profile, case, result | {"spk": stranger}, read) == "MISMATCH"
    assert (
        assess(engine, profile, case, result | {"text": "громкость 42"}, read)
        == "no_name"
    )
    read.assert_not_called()
    assert assess(engine, profile, case, result, read) == "proposal_matched"
    read.return_value = "Аки, громкость на 45 процентов"
    assert assess(engine, profile, case, result, read) == "unclear"
    assert (
        assess(engine, profile, case, result | {"result": [{"conf": 1.0}]}, read)
        == "matched"
    )
    assert read.call_count == 2


def test_spoken_device_two_is_confirmed_and_sets_the_second_endpoint(
    tmp_path, monkeypatch
):
    import sys
    from types import SimpleNamespace

    from aki import control

    api = Mock()
    api.GetAllDevices.return_value = DEVICES
    roles = SimpleNamespace(eConsole=0, eMultimedia=1)
    monkeypatch.setitem(sys.modules, "pythoncom", Mock())
    monkeypatch.setitem(
        sys.modules, "pycaw.utils", SimpleNamespace(AudioUtilities=api, ERole=roles)
    )
    monkeypatch.setattr(control, "windows", lambda: None)
    confirm = Mock(return_value=False)
    with closing(Store(tmp_path)) as db:
        app = create(db, desktop=Mock(), confirm=confirm)
        app.ai = None
        query = "переключи звук на устройства два"
        assert "Отменено" in app.run(query, "voice")
        confirm.assert_called_once_with(2, query)
        api.GetAllDevices.assert_not_called()
        confirm.return_value = True
        assert "Headphones" in app.run(query, "voice")
        api.SetDefaultDevice.assert_called_once_with("usb", [0, 1])
