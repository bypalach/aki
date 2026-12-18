"""Describe the included UI screenshot without capturing a real desktop."""

from argparse import ArgumentParser
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from PIL import Image

from aki.assistant import create
from aki.storage import Store
from aki.vision import describe, encode


def check(models):
    with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
        e = create(db, desktop=Mock())
        e.ai.models_root = models
        with Image.open(
            Path(__file__).resolve().parents[1] / "docs" / "home.png"
        ) as image:
            image.thumbnail((448, 336))
            caption = describe(e, encode(image), max_tokens=64)
        print(caption, flush=True)
        assert caption and not e.desktop.mock_calls
        print(
            "PASS: generated a caption without invoking skills. Review semantics manually."
        )


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("models", type=Path)
    check(parser.parse_args().models)
