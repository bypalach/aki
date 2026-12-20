"""Opt-in public, read-only integration check. No browser, playback or user data."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from aki import channels, youtube
from aki.core import Engine
from aki.storage import Store

# Test inputs only. Simulate the user choosing their own handle where names collide.
CASES = (
    ("Александра Пушного", "@PushnoyRU"),
    ("SmarterEveryDay", "@smartereveryday"),
    ("@NASA", "@NASA"),
)


def probe():
    results = []
    with TemporaryDirectory() as root, closing(Store(Path(root))) as db:
        for name, expected in CASES:
            e = Engine(db)
            channels.install(e)
            e.desktop = Mock()
            text = e.run("Аки, зайди на канал " + name, "voice")
            if choice := e.reference.selection:
                print("Choice required", name, len(choice.options), flush=True)
                matches = [
                    index
                    for index, item in enumerate(choice.options, 1)
                    if item.handle.casefold() == expected.casefold()
                ]
                if len(matches) == 1:
                    text = e.run("Номер " + str(matches[0]), "voice")
            if e.reference.channel:
                answer = e.run("Включи последний ролик", "voice")
                state = "verified link" if e.reference.video else "unverified video"
                if e.reference.video:
                    expected_url = youtube.ORIGIN + "/watch?v=" + e.reference.video
                    if e.desktop.site.call_args.args != (expected_url,):
                        raise RuntimeError("Unexpected browser destination")
                    canonical = youtube.direct(youtube.address(expected))
                    if canonical.key != e.reference.channel:
                        raise RuntimeError(
                            "The selected channel differs from the requested handle"
                        )
            elif e.reference.selection:
                state, answer = "choice required", ""
            else:
                state, answer = "unverified channel", ""
            detail = " ".join((text + " " + answer).split())[:220].replace("::", " ")
            print(
                f"Probe {name} | {state} | {e.reference.channel} | {e.reference.video} | {detail}",
                flush=True,
            )
            results.append(state)
    count = results.count("verified link")
    print("Live public links verified:", count, "of", len(CASES), "(no playback)")
    if count != len(CASES):
        raise SystemExit("Some channels or publication links could not be confirmed.")


if __name__ == "__main__":
    probe()
