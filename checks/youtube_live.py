"""Opt-in public, read-only integration check. No browser, playback or user data."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from defusedxml import ElementTree

from aki import channels, youtube
from aki.core import Engine
from aki.storage import Store

# Test inputs only. Simulate the user choosing their own handle where names collide.
CASES = (
    ("Александра Пушного", "@PushnoyRU"),
    ("SmarterEveryDay", "@smartereveryday"),
    ("@NASA", "@NASA"),
)


def inspect_public_feed(key):
    """Report only identity, date counts and playability status, never raw pages."""
    try:
        data = youtube.read("/feeds/videos.xml", {"channel_id": key}, limit=1_000_000)
        root = ElementTree.fromstring(data, forbid_dtd=True)
        entries = root.findall(channels.ATOM + "entry")
        ids = {item.findtext(channels.YT_NS + "channelId") for item in entries}
        dates = [item.findtext(channels.ATOM + "published") for item in entries]
        root_id = root.findtext(channels.YT_NS + "channelId")

        def kind(value):
            return (
                "full"
                if value == key
                else "suffix"
                if value == key[2:]
                else "other"
                if value
                else "missing"
            )

        print(
            "Feed",
            key,
            "root",
            kind(root_id),
            "entries",
            len(entries),
            "owners",
            sorted(kind(i) for i in ids),
            "distinct dates",
            len(set(dates)),
            "missing dates",
            dates.count(None),
            flush=True,
        )
        if entries:
            import re

            vid = entries[0].findtext(channels.YT_NS + "videoId")
            if re.fullmatch(youtube.VIDEO, vid or ""):
                page = youtube.read("/watch", {"v": vid}).decode("utf-8", "replace")
                player = youtube._json(page, "ytInitialPlayerResponse")
                print(
                    "Player",
                    key,
                    "status",
                    youtube.caption(
                        str(youtube._at(player, "playabilityStatus", "status"))
                    ),
                    "owner",
                    kind(youtube._at(player, "videoDetails", "channelId")),
                    "id matches",
                    youtube._at(player, "videoDetails", "videoId") == vid,
                    flush=True,
                )
    except Exception as exc:
        print("Feed diagnostic unavailable", type(exc).__name__, flush=True)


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
                if not e.reference.video:
                    inspect_public_feed(e.reference.channel)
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
