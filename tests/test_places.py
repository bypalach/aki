"""Resolve local destinations without OS launches, HTTP or an LLM."""
import re
import socket
from unittest.mock import Mock

import pytest

from aki import places
from aki.assistant import create
from aki.storage import Store


def test_catalog_offline(tmp_path, monkeypatch):
    engine = create(Store(tmp_path))
    engine.ai = None
    launch = Mock(return_value="ok")
    monkeypatch.setattr(places, "launch", launch)
    monkeypatch.setattr(socket, "create_connection", lambda *a: pytest.fail("network"))
    for target, names in places.PLACES.items():
        for name in names.split("|"):
            for verb in ("Зайди в", "Открой"):
                assert engine.run(f"Аки, {verb} {name}", "voice") == "ok", name
                launch.assert_called_once_with(target)
                launch.reset_mock()
        for origin in ("model", "phone"):
            assert "Недоступно" in engine.run("Открой " + names.split("|")[0], origin)
            launch.assert_not_called()
    assert all(re.fullmatch("[a-z-]+", k) for k in places.SETTINGS)


def test_os_allow_list(tmp_path, monkeypatch):
    monkeypatch.setattr(places, "windows", lambda: None)
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    start = Mock()
    popen = Mock()
    monkeypatch.setattr(places.os, "startfile", start, raising=False)
    monkeypatch.setattr(places.subprocess, "Popen", popen)
    with pytest.raises(ValueError):
        places.launch("cmd.exe")
    start.assert_not_called()
    popen.assert_not_called()
    places.launch("Taskmgr.exe")
    start.assert_called_once_with(tmp_path / "System32/Taskmgr.exe")
    places.launch("privacy-microphone")
    start.assert_called_with("ms-settings:privacy-microphone")
    places.launch("devmgmt.msc")
    root = tmp_path / "System32"
    popen.assert_called_once_with([str(root / "mmc.exe"), str(root / "devmgmt.msc")])
