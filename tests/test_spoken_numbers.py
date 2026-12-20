"""Exercise the registered command and permission paths without hardware access."""

from contextlib import closing
from unittest.mock import Mock
import sys

import pytest

from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def engine(tmp_path):
    with closing(Store(tmp_path)) as db:
        e = create(db, confirm=Mock(return_value=False))
        e.ai = Mock(side_effect=AssertionError("unexpected chat"))
        yield e
        e.ai.assert_not_called()


@pytest.mark.parametrize(
    ("phrase", "name"),
    [
        ("устройство вывода", "system_output"),
        ("устройства вывода", "system_output"),
        ("вывод голоса два", "output"),
        ("вывод голоса 999", "output"),
        ("переключи звук на устройство два", "system_output"),
        ("переключи звук на устройство девяносто девять", "system_output"),
        ("переключи звук на устройство 99", "system_output"),
        ("отмени последний таймера", "cancel_timer"),
    ],
)
def test_approval_still_required(engine, phrase, name):
    assert engine.match(phrase)[0].name == name
    assert engine.run("Аки, " + phrase, "voice") == "Отменено."
    engine.confirm.assert_called_once_with(2, phrase)


@pytest.mark.parametrize(
    ("suffix", "bounds"),
    [
        ("", (1, 100)),
        (" от один до десять", (1, 10)),
        (" от одного до десяти", (1, 10)),
        (" от двадцати трёх до ста", (23, 100)),
        (" от 0 до 999999999", (0, 999999999)),
    ],
)
def test_random_range(engine, monkeypatch, suffix, bounds):
    randint = Mock(return_value=bounds[0])
    monkeypatch.setattr("aki.productivity.random.randint", randint)
    assert engine.run("Аки, случайное число" + suffix, "voice") == str(bounds[0])
    randint.assert_called_once_with(*bounds)


@pytest.mark.parametrize(
    "phrase",
    [
        "вывод голоса 1000",
        "переключи звук на устройство сто",
        "переключи звук на устройство 100",
        "переключи звук на устройство два три",
        "вывод голоса один два",
        "случайное число от 1 до 1000000000",
        "случайное число от одного до семи восьми",
    ],
)
def test_no_partial_or_oversize_numbers(engine, phrase):
    assert engine.match(phrase)[0] is None


def test_device_indices_and_calendar(engine, monkeypatch):
    engine.confirm.return_value = True
    monkeypatch.setattr("aki.voice.devices", lambda: [(2, "USB", 0, 1)])
    assert engine.run("вывод голоса два", "voice") == "Вывод Silero • USB"
    assert engine.db.get("output") == 2
    monkeypatch.setattr("aki.control.windows", lambda: None)
    monkeypatch.setitem(sys.modules, "pythoncom", Mock())
    pycaw = Mock()
    pycaw.AudioUtilities.GetAllDevices.return_value = [
        Mock(id="first", FriendlyName="Динамики"),
        Mock(id="second", FriendlyName="USB"),
    ]
    monkeypatch.setitem(sys.modules, "pycaw.utils", pycaw)
    assert (
        engine.run("переключи звук на устройство два", "voice") == "Вывод Windows • USB"
    )
    assert pycaw.AudioUtilities.SetDefaultDevice.call_args.args[0] == "second"
    assert engine.run("календари", "voice") == "Событий нет."
