"""ASR inflections may only resolve a complete, fixed Windows destination."""

from unittest.mock import Mock

import pytest

from aki import places
from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def engine(tmp_path):
    e = create(Store(tmp_path), desktop=Mock())
    e.ai = Mock(side_effect=AssertionError("No LLM"))
    yield e
    e.ai.assert_not_called()
    e.db.close()


@pytest.mark.parametrize(
    "label,key",
    [
        ("параметры хранилище", "storagesense"),
        ("авто загрузку", "startupapps"),
        ("установленные приложение", "appsfeatures"),
        ("приложение по-умолчанию", "defaultapps"),
        ("настройки записи игры", "gaming-gamedvr"),
        ("персонализации", "personalization"),
        ("тема оформление", "themes"),
        ("устранения неполадок", "troubleshoot"),
        ("панели управления", "control.exe"),
        ("мониторы ресурсов", "resmon.exe"),
        ("управления дисками", "diskmgmt.msc"),
        ("службы виндоус", "services.msc"),
        ("версию виндовс", "winver.exe"),
        ("настройки ю эс би", "usb"),
        ("мобильную точку доступа", "network-mobilehotspot"),
    ],
)
def test_complete_label(engine, monkeypatch, label, key):
    launch = Mock(return_value="ok")
    monkeypatch.setattr(places, "launch", launch)
    assert engine.run("Аки, открой " + label, "voice") == "ok"
    launch.assert_called_once_with(key)
    assert not engine.desktop.mock_calls


@pytest.mark.parametrize(
    "text",
    [
        "открой",
        "открой настройки",
        "открой версию",
        "открой центр обновления",
        "открой службы",
        "открой параметры вода",
        "открой панели управления сетью",
        "открой управления дисками D",
        "открой настройки ю эс би камеры",
        "найди как открыть диспетчер задач",
        "не открывай автозагрузку",
    ],
)
def test_do_not_guess_destination(engine, text):
    skill, _ = engine.match("Аки, " + text)
    assert not skill or not skill.name.startswith("place_")
