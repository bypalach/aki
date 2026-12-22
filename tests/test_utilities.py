"""All I/O goes to test doubles or to pytest's temporary Documents directory."""

from types import SimpleNamespace as NS
from unittest.mock import Mock
import socket
import sys
import pytest
from PIL import Image

from aki import utilities as u
from aki.assistant import create
from aki.storage import Store


@pytest.fixture
def offline(tmp_path, monkeypatch):
    def denied(*a, **kw):
        pytest.fail("unexpected network or LLM call")

    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setitem(sys.modules, "llama_cpp", None)
    e = create(Store(tmp_path), confirm=Mock(return_value=True))
    e.ai = None
    monkeypatch.setattr(u.windows, "windows", lambda: None)
    yield e
    e.db.close()


def test_metrics_offline(offline, monkeypatch):
    e = offline
    monkeypatch.setattr(
        u.psutil,
        "sensors_battery",
        lambda: NS(percent=73, power_plugged=False, secsleft=3600),
    )
    monkeypatch.setattr(u.psutil, "cpu_freq", lambda: NS(current=2200))
    monkeypatch.setattr(
        u.psutil, "net_io_counters", lambda: NS(bytes_recv=2**20, bytes_sent=2**20)
    )
    monkeypatch.setattr(
        u.psutil, "disk_io_counters", lambda: NS(read_bytes=2**30, write_bytes=2**21)
    )
    monkeypatch.setattr(u.psutil, "net_if_stats", lambda: {"wifi": NS(isup=True)})
    monkeypatch.setitem(
        sys.modules,
        "win32api",
        NS(
            EnumDisplayMonitors=lambda: [(1, None, None)],
            GetMonitorInfo=lambda handle: {"Monitor": (-1280, 0, 0, 720), "Flags": 1},
        ),
    )
    checks = {
        "battery": "73%",
        "remaining": "1 ч",
        "uptime": "загрузки ОС",
        "version": u.platform.system(),
        "cores": "Потоки",
        "frequency": "2200",
        "network": "получено 1",
        "disk_io": "записано 2",
        "interfaces": "wifi",
        "displays": "1280 × 720",
        "process_count": "Процессов",
    }
    assert checks.keys() == u.METRICS.keys()
    for key, (phrases, _) in u.METRICS.items():
        for query in phrases.split("|"):
            assert checks[key] in e.run("Аки, ну, " + query, "voice"), query
    assert e.run("Сколько будет два плюс три") == "5"
    assert "Недоступно" in e.run("Покажи активные сетевые адаптеры", "phone")
    monkeypatch.setattr(u.psutil, "sensors_battery", lambda: None)
    assert "не нашла" in e.run("Заряд ноутбука")


def test_local_files_only(offline):
    e = offline
    root = e.db.root / "Documents"
    (root / "архив").mkdir()
    (root / "план.txt").write_text("Раз два три", encoding="utf-8")
    (root / "test.exe").touch()
    for k, match in {
        "latest": "план.txt",
        "largest": "план.txt",
        "folders": "архив",
        "totals": "1 файлов",
    }.items():
        for query in u.LISTS[k].split("|"):
            result = e.run(query, "voice")
            assert match in result and "exe" not in result, result
    assert "Слов • 3" in e.run("сколько слов в файле план точка текст")
    assert "Слов • 3" in e.run("посчитай слова файле план точка текст", "voice")
    assert "Изменён" in e.run("размер файла план.txt")
    assert "Не удалось" in e.run("размер файла ../план.txt")
    assert "Не удалось" in e.run("размер файла test.exe")
    assert "Недоступно" in e.run("покажи папки аки", "phone")
    e.confirm.return_value = False
    assert "Отменено" in e.run("размер файла план.txt")


@pytest.mark.parametrize(
    "key,before,expected",
    [
        ("stats", "Три разных слова", "Слов • 3"),
        ("upper", "Тест 4", "ТЕСТ 4"),
        ("lower", "Ёж", "ёж"),
        ("sort", "Б\nА", "А\r\nБ"),
        ("unique", "2\n1\n2", "2\r\n1"),
        ("empty", "а\n \nб", "а\r\nб"),
        ("spaces", "План   24", "План 24"),
        ("join", "А\nБ", "А Б"),
    ],
)
def test_clipboard_actions(offline, key, before, expected, monkeypatch):
    cb = Mock()
    monkeypatch.setitem(sys.modules, "win32clipboard", cb)
    cb.GetClipboardData.return_value = before
    for query in u.CLIP[key].split("|"):
        result = offline.run(query, "voice")
        assert offline.confirm.call_args.args[0] == 3
        if key == "stats":
            assert expected in result
            cb.EmptyClipboard.assert_not_called()
        else:
            cb.SetClipboardText.assert_called_once_with(expected, 13)
        cb.CloseClipboard.assert_called_once()
        cb.reset_mock()


def test_no_clipboard_disclosure(offline, monkeypatch):
    cb = Mock()
    monkeypatch.setitem(sys.modules, "win32clipboard", cb)
    query = "отсортируй строки в буфере"
    assert "Недоступно" in offline.run(query, "phone")
    offline.confirm.return_value = False
    assert "Отменено" in offline.run(query)
    cb.OpenClipboard.assert_not_called()
    offline.confirm.return_value = True
    cb.GetClipboardData.return_value = "Пароль 1234"
    assert "секреты" in offline.run(query)
    cb.EmptyClipboard.assert_not_called()
    cb.CloseClipboard.assert_called_once()
    offline.capture_screen = lambda: Image.new("RGB", (10, 8), "red")
    assert "Снимок" in offline.run("Скопируй экран в буфер")
    fmt, dib = cb.SetClipboardData.call_args.args
    assert fmt == 8 and int.from_bytes(dib[4:8], "little") == 10
