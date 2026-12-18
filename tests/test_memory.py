from aki.core import Engine
from aki.storage import Store
from aki import basic, memory
from unittest.mock import Mock


def test_memory(tmp_path):
    d = Mock()
    d.app.return_value = "ok"
    e = Engine(Store(tmp_path))
    basic.install(e, d)
    memory.install(e)
    e.run("запомни, что мой любимый браузер Chrome")
    e.run("открой браузер")
    d.app.assert_called_once_with("chrome")
    e.run("запомни мой пароль abc")
    e.run("очисти память")
    assert len(e.db.rows("memory")) == 1
    assert "chrome" in e.run("что ты обо мне помнишь?").lower()
    e.confirm = lambda *_: True
    e.run("забудь последнее")
    assert not e.db.rows("memory")
