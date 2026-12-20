"""Persistent local state. No raw conversation or audio in the event log."""

import json, os, re, sqlite3, threading
from pathlib import Path

SECRET = re.compile(
    r"парол|токен|секрет|ключ (?:доступа|api)|банковск|карт[ыау] |код (?:из|подтверждения)|password|api.?key|bearer|cvv|cvc|pin.?код|пин.?код|(?:\d[ -]?){12}|[a-zA-Z0-9_-]{28,}",
    re.I,
)


def home():
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local/share")) / "AKI"


class Store:
    def __init__(self, root=None):
        self.root = Path(root or home())
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "aki.db", check_same_thread=False)
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS prefs(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, body TEXT, due REAL, stamp TEXT DEFAULT (datetime('now','localtime')));
        CREATE INDEX IF NOT EXISTS idx_items ON items(kind,due);
        PRAGMA user_version=1;
        """)

    def get(self, k, default=None):
        with self.lock:
            row = self.db.execute("SELECT v FROM prefs WHERE k=?", (k,)).fetchone()
            return json.loads(row[0]) if row else default

    def set(self, k, v):
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO prefs VALUES(?,?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )

    def add(self, kind, body, due=None):
        if kind != "event" and SECRET.search(body):
            raise ValueError("Похоже на секрет. Сохранение отменено.")
        with self.lock, self.db:
            cur = self.db.execute(
                "INSERT INTO items(kind,body,due) VALUES(?,?,?)", (kind, body, due)
            )
            if kind == "diagnostic":
                self.db.execute(
                    "DELETE FROM items WHERE kind='diagnostic' AND id <= (SELECT id FROM items WHERE kind='diagnostic' ORDER BY id DESC LIMIT 1 OFFSET 500)"
                )
            if kind == "event":
                self.db.execute(
                    "DELETE FROM items WHERE kind='event' AND id <= (SELECT id FROM items WHERE kind='event' ORDER BY id DESC LIMIT 1 OFFSET 1000)"
                )
            return cur.lastrowid

    def rows(self, kind):
        with self.lock:
            return self.db.execute(
                "SELECT id,body,due,stamp FROM items WHERE kind=? ORDER BY id DESC",
                (kind,),
            ).fetchall()

    def edit(self, kind, i, body, due=None):
        if SECRET.search(body) or not body.strip():
            raise ValueError("Проверьте текст на секреты или пустые строки.")
        with self.lock, self.db:
            changed = self.db.execute(
                "UPDATE items SET body=?, due=COALESCE(?,due) WHERE id=? AND kind=?",
                (body, due if kind == "alarm" else None, i, kind),
            )
            if changed.rowcount != 1:
                raise ValueError("Запись уже удалена или событие наступило.")

    def set_task_done(self, i, done):
        old, new = ("task", "done") if done else ("done", "task")
        with self.lock, self.db:
            if (
                self.db.execute(
                    "UPDATE items SET kind=? WHERE id=? AND kind=?", (new, i, old)
                ).rowcount
                != 1
            ):
                raise ValueError("Задача уже изменена.")

    def remove(self, kind, i=None):
        with self.lock, self.db:
            self.db.execute(
                "DELETE FROM items WHERE kind=? AND (? IS NULL OR id=?)", (kind, i, i)
            )

    def take_due(self, now):
        with self.lock, self.db:
            rows = self.db.execute(
                "SELECT body FROM items WHERE kind='alarm' AND due<=? ORDER BY due",
                (now,),
            ).fetchall()
            self.db.execute("DELETE FROM items WHERE kind='alarm' AND due<=?", (now,))
            return [r[0] for r in rows]

    def close(self):
        with self.lock:
            self.db.close()
