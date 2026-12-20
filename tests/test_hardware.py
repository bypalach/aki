"""Device inventory, including conditions when providers are unavailable."""

from unittest.mock import Mock
from aki import hardware, windows
from aki.storage import Store


def test_software_only(tmp_path, monkeypatch):
    monkeypatch.setattr(hardware, "query", lambda _: None)
    monkeypatch.setattr(hardware, "devices", Mock(side_effect=OSError("no audio")))
    monkeypatch.setattr(hardware, "nvidia", lambda: "")
    info, devices = hardware.discover(tmp_path)
    assert (
        devices == [] and info["Видео"] == "Нет данных" and info["Вычисления"] == "CPU"
    )
    assert "ЦП" in hardware.detailed(tmp_path)


def test_engine_readings():
    assert hardware.readings(None) == []
    assert hardware.readings(dict(temps=[dict(Name="CPU", Value=None)])) == []
    data = dict(
        temps=[dict(Name="CPU Package", Value=46.1)],
        engines=[
            dict(Name="pid_1245_luid_x_eng_0_3D", UtilizationPercentage=30),
            dict(Name="pid_673_luid_x_eng_0_3D", UtilizationPercentage=34),
            dict(Name="pid_673_luid_x_eng_1_copy", UtilizationPercentage=14),
        ],
    )
    output = hardware.readings(data)
    assert output[0] == "CPU Package 46 °C" and output[1].endswith("64%")


def test_packaged_programs(monkeypatch, tmp_path):
    monkeypatch.setenv("ProgramData", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    app_id = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    monkeypatch.setattr(
        windows,
        "query",
        lambda _: [
            dict(Name="Калькулятор", AppID=app_id),
            dict(Name="Посторонний", AppID="accidental input"),
        ],
    )
    monkeypatch.setattr("aki.catalog.app_paths", lambda: ())
    programs = windows.scan()
    assert programs == {"калькулятор": windows.APP_DIR + app_id}
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(windows, "windows", lambda: None)
    launcher = Mock()
    monkeypatch.setattr(windows.subprocess, "Popen", launcher)
    db = Store(tmp_path)
    db.set("apps", programs)
    windows.Desktop(db).app("калькулятор")
    launcher.assert_called_once_with(
        [str(tmp_path / "explorer.exe"), windows.APP_DIR + app_id]
    )


def test_recommendation_respects_disk_and_memory():
    for ram, space, model in [
        (8, 4, "Qwen3 1.7B"),
        (12, 10, "Qwen3 4B"),
        (24, 20, "Qwen3 8B"),
        (32, 3, "Qwen3 1.7B"),
    ]:
        assert hardware.suggest_model(ram, space) == model
    assert "без модели" in hardware.suggest_model(4, 200)


def test_sites_use_trusted_browser_only(tmp_path, monkeypatch):
    import pytest

    launcher = Mock()
    default = Mock(return_value=True)
    monkeypatch.setattr(windows.webbrowser, "open_new_tab", default)
    monkeypatch.setattr(windows.subprocess, "Popen", launcher)
    monkeypatch.setattr(windows, "preferred_browser", lambda _: tmp_path / "chrome.exe")
    d = windows.Desktop(Store(tmp_path))
    d.site("https://www.youtube.com/")
    launcher.assert_called_once_with(
        [str(tmp_path / "chrome.exe"), "https://www.youtube.com/"]
    )
    assert not default.called
    with pytest.raises(ValueError):
        d.site("file:///example")
    launcher.assert_called_once()
