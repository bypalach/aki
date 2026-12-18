"""Run from the 0.1.3 source tree. Matching only, without calling any action."""

from tempfile import TemporaryDirectory
from contextlib import closing
from unittest.mock import Mock
from runpy import run_path
from aki.assistant import create
from aki.storage import Store
from aki.core import activate

cases = run_path("tests/test_commands.py")["cases"]
assert len(cases) == len({phrase for name, phrase in cases}) == 117
with TemporaryDirectory() as root, closing(Store(root)) as db:
    desktop = Mock()
    engine = create(db, desktop=desktop)
    print("Unique Russian commands", len(cases))
    problems = []
    for prefix in ["Аки, ", "Эй, Аки, ", "Слушай, Аки, ", "AKI ", ""]:
        accepted = 0
        for expected, phrase in cases:
            raw = prefix + phrase + "!"
            text = activate(raw, manual=not prefix)
            if not prefix:
                assert not activate(raw)
            parts = engine.split_sequence(text, "voice")
            skill = engine.match(text)[0] if text else None
            if len(parts) != 1 or not skill or skill.name != expected:
                problems.append((raw, expected, skill.name if skill else "?", parts))
            else:
                accepted += 1
        print(prefix.strip() or "manual", accepted)
    assert not desktop.mock_calls and not db.rows("event")
    print("total mismatched", len(problems))
    if problems:
        print(problems[:4])
    assert not problems
    print("PASS 585 text-to-intent combinations. No audio or system actions.")
