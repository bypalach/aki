"""Run the bundled Russian PDF through the isolated reader and optionally local Qwen."""

import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from aki.storage import Store
from aki.assistant import create
from aki.files import import_document
from aki.documents import read_document


def check(models=None):
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        desktop = Mock()
        approvals = []

        def approve(level, command):
            approvals.append((level, command))
            return level == 3 and command == "проанализируй файл aki-guide-ru.pdf"

        e = create(db, approve, desktop)
        root = db.root / "Documents"
        source = Path(__file__).resolve().parents[1] / "docs" / "AKI-guide-ru.pdf"
        filename = import_document(root, source)
        text = read_document(root / filename)
        assert (
            "Первый запуск" in text
            and "Голос и управление" in text
            and "AKI-Setup.exe" in text
        )
        print("OK Russian PDF, extracted", len(text), "characters", flush=True)
        if models is not None:
            db.set("mode", "Экономичный")
            db.set("llm", "Qwen3 1.7B")
            e.ai.models_root = models
            try:
                output = e.run("проанализируй файл " + filename)
                print(output, flush=True)
                assert (
                    len(approvals) == 1
                    and not output.startswith("Не удалось")
                    and "aki" in output.lower()
                )
            finally:
                e.ai.unload()
        assert not e.chat.history and not desktop.mock_calls
        print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=Path)
    check(parser.parse_args().models)
