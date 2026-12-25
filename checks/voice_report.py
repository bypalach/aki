"""Recreate 0.1.12 voice settings in an empty Qt profile with synthetic speech.

Run with python -m checks.voice_report MODELS. Never read an existing profile,
contact a service, use a microphone or launch a Windows application.
"""

import os
import sys
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np

from aki import diagnostics, window_actions
from aki.storage import Store
from checks.pcm_input import callback_driver
from aki.voice import resample
from aki.voice_log import phrase_rows
from checks.voice_routes import blocks, warm_review


def reject(*args, **kwargs):
    raise AssertionError("Not allowed in this test")


def verify(root, *, warmup=False):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from aki.ui import Window

    app = QApplication.instance() or QApplication([])
    target = window_actions.Target(77, 101, "Домой", "discord", "Chrome_WidgetWin_1")
    other = window_actions.Target(88, 102, "Discord", "chrome", "Chrome_WidgetWin_1")
    driver, stream = callback_driver()
    with (
        TemporaryDirectory() as tmp,
        closing(Store(tmp)) as db,
        patch.dict(sys.modules, sounddevice=driver),
        patch("aki.voice.denied", return_value=False),
        patch("aki.audio_status.denied", return_value=False),
        patch("socket.socket.connect", reject),
        patch("socket.getaddrinfo", reject),
        patch("webbrowser.open_new_tab", reject),
        patch("aki.windows.scan", return_value={"discord": "Discord.lnk"}),
        patch("aki.places.launch", return_value="Task Manager") as task,
        patch("aki.window_actions.visible", return_value=[other, target]),
        patch("aki.window_actions.activate") as activate,
    ):
        db.set("speaker", "aidar")
        db.set("speak", False)
        db.set("okay", True)
        db.set("hard_mute", True)
        w = Window(db, boot=False)
        w.show()
        v = w.voice
        v.root = v.rec.root = v.pool.root = root
        db.set("stt_primary", "vosk")
        v.builtin = root / "v4_ru.pt"
        w.transcripts.rec.root = root
        w.profile.load = Mock(side_effect=reject)
        w.engine.ai = Mock(side_effect=reject)
        w.engine.desktop.app = Mock(side_effect=reject)
        w.engine.desktop.site = Mock(side_effect=reject)
        w.engine.catalog.launch = Mock(return_value="Discord")
        w.engine.confirm = Mock(return_value=False)
        allowed = {"app", "time", "sleep", "wake", "place_Taskmgr.exe", "desk_switch"}
        for name, skill in w.engine.skills.items():
            if name not in allowed:
                w.engine.skills[name] = replace(skill, fn=reject, prepare=None)
        w.navigate(6)
        w.any_voice.click()
        w.command_giga.click()
        w.voice_log.click()
        w.listen_start.click()
        assert not db.get("verify", True) and not db.get("free", False)
        assert all(
            db.get(k) for k in ("command_giga", "voice_log", "okay", "listen_start")
        )

        def run(mode, phrases, expected, *, approve_discord=False):
            data = np.concatenate(
                [np.pad(resample(v.render(t), 24000), (3200, 24000)) for t in phrases]
            )
            stream.read.side_effect = blocks(data)
            w.recent_voice = ("", 0)
            db.remove("diagnostic")
            before = w.turn
            background = mode == "CONTINUOUS"
            button = {
                "WAKE_TEST": w.wake_button,
                "CONTINUOUS": w.background_button,
                "ONCE": w.mic_button,
            }[mode]
            button.click()
            end = time.monotonic() + 30
            try:
                while time.monotonic() < end:
                    app.processEvents()
                    codes = [r[1] for r in reversed(db.rows("diagnostic"))]
                    if w.voice_offer:
                        assert not w.busy and w.turn == before
                        assert (mode, phrases) in (
                            ("ONCE", ["Открой дискорд"]),
                            ("CONTINUOUS", ["Аки, открой дискорд"]),
                        )
                        assert not w.engine.catalog.launch.called
                        prompt = w.voice_offer.text().lower()
                        assert "дискорд" in prompt or "discord" in prompt
                        if approve_discord:
                            w.voice_offer.button(QMessageBox.Yes).click()
                            continue
                        w.voice_offer.button(QMessageBox.No).click()
                        break
                    if (
                        expected in codes
                        and not w.busy
                        and (background or w.microphone == "off")
                    ):
                        break
                    if "NO_NAME" in codes or any(
                        k in codes
                        for k in (
                            "ASR_FAIL",
                            "PROFILE",
                            "SLEEP",
                            "LOCAL_FAIL",
                            "CLARIFY",
                            "UNCLEAR",
                        )
                    ):
                        break
                    time.sleep(0.01)
            finally:
                if background or w.microphone != "off":
                    w.hard_mute()
                if v.capture:
                    v.capture.join(5)
                    assert not v.capture.is_alive()
                app.processEvents()
            codes = [r[1] for r in reversed(db.rows("diagnostic"))]
            print(*codes, flush=True)
            assert expected in codes and mode in codes
            assert not set(codes).intersection(
                {"ASR_FAIL", "LOCAL_FAIL", "CHAT", "PROFILE", "VERIFIED"}
            )
            deliveries = int(expected in ("DONE", "CANCEL"))
            assert w.turn == before + deliveries and codes.count("VOICE") == deliveries
            if deliveries:
                assert "ANY" in codes
            assert w.microphone == "off"
            return codes

        try:
            run("WAKE_TEST", ["Аки, который час"], "WAKE_FOUND")
            assert db.get("hard_mute") and w.wake_preview_timer.isActive()
            assert "который час" in w.probe_info.text() and not phrase_rows(db)
            w.navigate(0)
            assert not w.wake_preview_timer.isActive()
            assert "который час" not in w.probe_info.text()
            w.navigate(6)
            run("WAKE_TEST", ["Окей, который час"], "WAKE_ALIAS")
            w.navigate(0)
            assert not phrase_rows(db)
            run("CONTINUOUS", ["Открой дискорд"], "NO_NAME")
            assert not phrase_rows(db)
            for words in [["Аки, который час"], ["Аки", "Который час"]]:
                codes = run("CONTINUOUS", words, "DONE")
                assert {"ANY", "CLOCK", "VOICE"} <= set(codes)
                assert ("WAIT" in codes) == (len(words) == 2)
            run("ONCE", ["Открой диспетчер задач"], "DONE")
            task.assert_called_once_with("Taskmgr.exe")
            if warmup:
                warm_review(v)
            # In this particular clip the short manual phrase is ambiguous.
            # Simulate both choices on a verified prompt. No real launcher is used.
            run("ONCE", ["Открой дискорд"], "GIGA_PROPOSAL")
            w.engine.catalog.launch.assert_not_called()
            codes = run("ONCE", ["Открой дискорд"], "DONE", approve_discord=True)
            assert codes.index("GIGA_PROPOSAL") < codes.index("VOICE")
            assert w.engine.catalog.launch.call_count == 1
            assert w.engine.catalog.launch.call_args.args[0].path == "Discord.lnk"
            w.engine.catalog.launch.reset_mock()
            named = ["Аки, открой дискорд"]
            run("CONTINUOUS", named, "GIGA_PROPOSAL")
            w.engine.catalog.launch.assert_not_called()
            codes = run("CONTINUOUS", named, "DONE", approve_discord=True)
            assert codes.index("GIGA_PROPOSAL") < codes.index("VOICE")
            assert w.engine.catalog.launch.call_count == 1
            assert w.engine.catalog.launch.call_args.args[0].path == "Discord.lnk"
            run("CONTINUOUS", ["Аки, переключись на дискорд"], "CANCEL")
            activate.assert_not_called()
            assert "discord • Домой" in w.engine.confirm.call_args.args[1]
            w.engine.confirm.return_value = True
            run("CONTINUOUS", ["Аки, переключись на дискорд"], "DONE")
            activate.assert_called_once_with(target)
            run("CONTINUOUS", ["Аки, усни"], "DONE")
            assert w.engine.sleeping
            run("CONTINUOUS", ["Аки, проснись"], "DONE")
            assert not w.engine.sleeping
            assert not w.profile.path.exists()
            w.profile.load.assert_not_called()
            w.engine.ai.assert_not_called()
            w.engine.desktop.app.assert_not_called()
            w.engine.desktop.site.assert_not_called()
            assert any("который час" in line for line in phrase_rows(db).values())
            assert "Речь ·" not in diagnostics.report(db)
            assert not list(db.root.rglob("*.wav"))
            print(
                "PASS Qt / synthetic input / any voice / no live devices or OS actions"
            )
        finally:
            w.quit()


if __name__ == "__main__":
    verify(Path(sys.argv[1]), warmup="--warmup" in sys.argv[2:])
