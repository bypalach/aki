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


def test_chat_private_and_bounded(tmp_path, monkeypatch):
    from aki.conversation import Conversation
    from aki.assistant import create

    db = Store(tmp_path)
    e = create(db)
    e.ai.generate = lambda messages: "Ответ"
    assert e.run("Кто ты?") == "Ответ"
    assert not e.chat.path.exists()
    assert not Conversation(db).history
    encrypted = {}

    def protect(data):
        encrypted[b"protected"] = data
        return b"protected"

    monkeypatch.setattr("aki.conversation.protect", protect)
    monkeypatch.setattr("aki.conversation.unprotect", encrypted.__getitem__)
    e.chat.clear()
    db.set("keep_dialog", True)
    for n in range(6):
        e.run(f"Расскажи историю {n}")
    assert e.chat.path.read_bytes() == b"protected"
    restored = Conversation(db)
    assert len(restored.history) == 6
    assert restored.history[0]["content"] == "Расскажи историю 3"
    assert not any("историю" in t for _, t, *_ in db.rows("event"))
    generation, _ = e.chat.snapshot()
    e.chat.add(generation, "пароль", "опасно")
    assert "опасно" not in str(e.chat.history)
    e.confirm = lambda *_: True
    e.run("Очисти память")
    e.chat.add(generation, "случайное сообщение", "устаревший ответ")
    assert not e.chat.path.exists() and not e.chat.history
    db.close()


def test_corrupt_context_does_not_break_boot(tmp_path):
    from aki.conversation import Conversation

    db = Store(tmp_path)
    db.set("keep_dialog", True)
    (tmp_path / "conversation.dpapi").write_bytes(b"bad")
    assert not Conversation(db).history
    assert db.get("keep_dialog") is False
    assert "Не удалось открыть" in db.rows("event")[0][1]
