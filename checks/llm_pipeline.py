"""Opt-in test for an installed GGUF. No network or desktop actions."""

import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from time import monotonic

from aki.assistant import create
from aki.storage import Store
from aki.models import CAT


def check(models, name):
    path = models / CAT[name].file
    if not path.is_file():
        raise FileNotFoundError(path)
    with TemporaryDirectory() as directory, closing(Store(directory)) as db:
        db.set("llm", name)
        db.set("mode", "Экономичный")
        # Point only the read-only model loader at the selected directory.
        if models.name != "models":
            raise ValueError("Pass a directory named models")
        engine = create(db, desktop=Mock())
        original = db.root
        db.root = models.parent
        try:
            start = monotonic()
            assert ":" in engine.run("Который час?")
            assert engine.ai.model is None
            reply = engine.run("Переведи на английский слово радуга. Только перевод.")
            print(name, "translation", reply, round(monotonic() - start, 1), flush=True)
            assert "rainbow" in reply.lower()
            confirmed = []
            engine.confirm = lambda level, cmd: confirmed.append((level, cmd)) or False
            reply = engine.run("Выполни покажи текущее время")
            print("proposal", confirmed, reply, flush=True)
            assert confirmed == [(1, "время")] and reply == "Отменено."
            assert not engine.desktop.mock_calls
        finally:
            db.root = original
            engine.ai.unload()
        assert engine.ai.model is None
        print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("model", choices=[m for m in CAT if m.startswith("Qwen3")])
    args = parser.parse_args()
    check(args.models, args.model)
