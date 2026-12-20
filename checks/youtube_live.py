"""Explicit public, read-only integration check. No browser, playback or user data."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from aki.channels import install
from aki.core import Engine
from aki.storage import Store

CASES = ("Александра Пушного", "SmarterEveryDay", "@NASA")


def probe():
    results = []
    with TemporaryDirectory() as root, closing(Store(Path(root))) as db:
        for name in CASES:
            e = Engine(db)
            install(e)
            e.desktop = Mock()
            text = e.run("Аки, зайди на канал " + name, "voice")
            if e.reference.channel:
                answer = e.run("Включи последний ролик", "voice")
                state = "verified" if e.reference.video else "unverified video"
            elif e.reference.selection:
                state, answer = "choice required", ""
            else:
                state, answer = "unverified channel", ""
            detail = " ".join((text + " " + answer).split())[:200].replace("::", " ")
            print(
                f"Probe {name} | {state} | {e.reference.channel} | {e.reference.video} | {detail}",
                flush=True,
            )
            results.append(state)
    print("Live results verified:", results.count("verified"), "of", len(CASES))
    if "verified" not in results:
        print(
            "No live videos confirmed. Network, identity and availability must be checked separately."
        )


if __name__ == "__main__":
    probe()
