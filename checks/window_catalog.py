"""Exercise catalogue and guide phrases through Qt without running an action."""

import os
from contextlib import closing
from dataclasses import replace
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, patch

import numpy as np

from aki.core import activate
from aki.storage import Store
from checks.action_guide import examples, groups


def check():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory() as root, closing(Store(root)) as db:
        db.set("speak", False)
        db.set("verify", True)
        window = Window(db, boot=False)
        window.show()
        engine = window.engine
        calls = []
        try:

            def simulate(name):
                def record(*args):
                    calls.append(name)
                    return "OK " + name

                return record

            engine.desktop = Mock(needs_focus=False)
            engine.confirm = Mock(return_value=True)
            engine.ai = Mock(side_effect=AssertionError("Unexpected Qwen"))
            window.voice.can_speak = lambda: False
            owner = np.eye(1, 256, dtype="f")[0]
            window.profile.path.touch()
            window.profile.load = lambda noisy=False: owner
            # Leave matching, permission checks, threads and the Qt reply intact.
            # Both execution and preparation can touch the host, so replace both.
            for name, skill in engine.skills.items():
                engine.skills[name] = replace(skill, fn=simulate(name), prepare=None)
            catalogue = [
                (key, activate(s.example, True)) for key, s in engine.skills.items()
            ]
            allowed = {
                key for section in groups().values() for row in section for key in row
            }
            variants = {
                phrase.lower().replace("ё", "е"): key
                for key, phrase in examples(engine)
                if key in allowed
            }
            guide = [(key, activate(phrase, True)) for phrase, key in variants.items()]
            errors = []
            for mode, dataset in (
                ("keys", catalogue),
                ("once", catalogue),
                ("continuous", catalogue),
                ("continuous", guide),
            ):
                immediate = 0
                count = 0
                for index, (key, text) in enumerate(dataset):
                    # Cap the cost of repainting the synthetic history.
                    if index % 20 == 0:
                        window.dialog.clear()
                        db.remove("event")
                        db.remove("diagnostic")
                    epoch = window.voice.epoch
                    calls.clear()
                    window.recent_voice = ("", 0)
                    turn = window.turn
                    if mode == "keys":
                        window.entry.setText(text)
                        QTest.keyClick(window.entry, Qt.Key_Return)
                    else:
                        words = ("аки " if mode == "continuous" else "") + text
                        window.heard(
                            mode,
                            None,
                            {
                                "spk": owner,
                                "spk_frames": 180,
                                "text": words,
                                "result": [
                                    {"word": x, "conf": 1.0} for x in words.split()
                                ],
                            },
                        )
                    app.processEvents()
                    deadline = monotonic() + 6
                    while window.busy:
                        assert monotonic() < deadline, (mode, key, "timeout")
                        QTest.qWait(2)
                    if key in ("silence", "mute_mic"):
                        # The two UI controls are intentionally consumed by
                        # Window.submit before entering the execution thread.
                        assert not calls and window.turn == turn
                        if key == "silence":
                            assert window.voice.epoch > epoch
                        else:
                            assert db.get("hard_mute") and window.voice.cancel.is_set()
                            db.set("hard_mute", False)
                            window.voice.cancel.clear()
                        immediate += 1
                    elif (
                        calls == [key]
                        and window.reply.text() == "OK " + key
                        and window.turn == turn + 1
                    ):
                        count += 1
                    else:
                        errors.append(
                            (
                                mode,
                                key,
                                text,
                                calls.copy(),
                                window.last_voice_step,
                                window.reply.text()[:80],
                            )
                        )
                        print("ERROR", errors[-1], flush=True)
                print(
                    mode,
                    len(dataset),
                    "handlers",
                    count,
                    "UI controls",
                    immediate,
                    flush=True,
                )
            engine.ai.assert_not_called()
            assert not engine.desktop.mock_calls
            assert not errors, len(errors)
        finally:
            window.quit()


def offline(*args, **kwargs):
    raise AssertionError("Network not permitted")


if __name__ == "__main__":
    with patch("socket.socket.connect", offline), patch("socket.getaddrinfo", offline):
        check()
