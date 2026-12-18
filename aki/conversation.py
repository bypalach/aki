"""Bounded chat context. Pair-wise, opt-in persistence via per-user Windows DPAPI."""

import json
import threading

from .storage import SECRET


def protect(data):
    import win32crypt

    return win32crypt.CryptProtectData(data, "AKI context", None, None, None, 1)


def unprotect(data):
    import win32crypt

    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]


class Conversation:
    """Only messages from private local model chat, never skill output or document data."""

    def __init__(self, db):
        self.db = db
        self.lock = threading.RLock()
        self.path = db.root / "conversation.dpapi"
        self.history = []
        self.generation = 0
        if db.get("keep_dialog", False) and self.path.exists():
            try:
                if self.path.stat().st_size > 65536:
                    raise ValueError()
                data = json.loads(unprotect(self.path.read_bytes()))
                if type(data) is not list or len(data) > 6 or len(data) % 2:
                    raise ValueError()
                for i, message in enumerate(data):
                    if (
                        set(message) != {"role", "content"}
                        or message["role"] != ("assistant" if i % 2 else "user")
                        or type(message["content"]) is not str
                        or len(message["content"]) > 350
                        or SECRET.search(message["content"])
                    ):
                        raise ValueError()
                self.history.extend(data)
            except Exception:
                db.set("keep_dialog", False)
                db.add("event", "Не удалось открыть контекст. Сохранение отключено.")

    def snapshot(self):
        with self.lock:
            return self.generation, [item.copy() for item in self.history]

    def add(self, generation, question, answer):
        if SECRET.search(question) or SECRET.search(answer):
            return
        with self.lock:
            # A reply started before the user cleared chat must never restore it.
            if generation != self.generation:
                return
            self.history[:] = self.history[-4:] + [
                dict(role="user", content=question[:350]),
                dict(role="assistant", content=answer[:350]),
            ]
            if not self.db.get("keep_dialog", False):
                return
            temporary = self.path.with_suffix(".tmp")
            try:
                data = json.dumps(self.history, ensure_ascii=False).encode("utf-8")
                temporary.write_bytes(protect(data))
                temporary.replace(self.path)
            except Exception:
                self.db.set("keep_dialog", False)
                self.db.add("event", "Сохранение контекста через DPAPI недоступно.")
            finally:
                temporary.unlink(missing_ok=True)

    def clear(self):
        with self.lock:
            self.generation += 1
            self.history.clear()
            self.path.unlink(missing_ok=True)
            self.path.with_suffix(".tmp").unlink(missing_ok=True)
