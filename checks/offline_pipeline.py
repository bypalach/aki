"""Standalone acceptance test. Deny DNS and outbound sockets in this Python process."""

from argparse import ArgumentParser
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import os
import sys
import time


def check(archive=None, llm=None, *, import_gguf=None, temp_dir=None):
    attempts = []

    def offline(event, _):
        if event in (
            "socket.connect",
            "socket.getaddrinfo",
            "socket.sendto",
            "socket.gethostbyname",
        ):
            attempts.append(event)
            raise OSError("Offline test")

    sys.addaudithook(offline)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from aki.ui import Window
    from aki.art import STYLE
    from aki.models import SPEECH_PACK, valid
    from aki.storage import Store

    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    with (
        TemporaryDirectory(prefix="Тест Аки ", dir=temp_dir) as tmp,
        closing(Store(tmp)) as db,
    ):
        db.set("tray", False)
        db.set("hot_enabled", False)
        w = Window(db, boot=False)
        w.show()
        app.processEvents()

        def until(ready, timeout=30):
            end = time.monotonic() + timeout
            while not ready():
                if time.monotonic() > end:
                    raise RuntimeError("Timeout")
                app.processEvents()
                time.sleep(0.005)
            app.processEvents()

        try:
            w.submit("Посчитай 6 * 7")
            until(lambda: not w.busy)
            assert w.reply.text() == "42"
            assert not w.engine.ai.model and w.microphone == "off"
            assert w.mobile.thread is None
            print("PASS Qt, local command, no LLM or microphone needed", flush=True)
            if archive:
                from aki.voice import resample, vad
                import numpy as np

                w.navigate(9)
                w.download(SPEECH_PACK, archive=archive)
                until(lambda: not w.downloading, 90)
                if not all(valid(w.voice.root, k, full=True) for k in SPEECH_PACK):
                    raise ValueError(w.model_status.text())
                assert w.progress.value() == 100 and "SHA-256" in w.model_status.text()
                db.set("speaker", "aidar")
                voice = w.voice
                audio = resample(voice.render("Аки, открой ютуб"), 24000)
                detector = vad(voice.root)
                for i in range(0, len(audio), 512):
                    detector.accept_waveform(audio[i : i + 512])
                detector.flush()
                assert not detector.empty()
                decoded = voice.rec.decode(
                    np.asarray(detector.front.samples, dtype="f").copy()
                )
                assert "ютуб" in decoded["text"] and len(decoded["spk"]) == 256
                print(
                    "PASS verified speech ZIP / synthetic audio / VAD / ASR / embedding",
                    flush=True,
                )
            if import_gguf:
                w.navigate(9)
                w.download((), gguf=import_gguf)
                until(lambda: not w.downloading, 300)
                if w.use_model.isHidden() or "1.7B" not in w.use_model.text():
                    raise ValueError(w.model_status.text())
                assert not w.engine.ai.model and w.progress.value() == 100
                w.use_model.click()
                assert db.get("llm") == "Qwen3 1.7B"
                assert not w.engine.ai.model
                print(
                    "PASS offline GGUF import / explicit selection / lazy load",
                    flush=True,
                )
            if llm or import_gguf:
                db.set("mode", "Экономичный")
                if llm:
                    db.set("llm", "Qwen3 1.7B")
                    w.engine.ai.models_root = llm
                w.engine.desktop = Mock()
                preview = []
                show = w.stream_answer

                def stream(turn, value):
                    preview.append(value)
                    show(turn, value)

                w.stream_answer = stream
                w.navigate(1)
                w.submit("Переведи на английский слово радуга. Только перевод.")
                until(lambda: not w.busy, 300)
                if "rainbow" not in w.reply.text().lower():
                    raise AssertionError(w.reply.text())
                assert preview and "<think>" not in "".join(preview)
                assert (
                    not w.engine.desktop.mock_calls
                    and w.dialog.toPlainText().count("AKI   •") == 2
                )
                print("PASS local Qwen3 and visible text stream", flush=True)
            assert not attempts, attempts
            print("PASS no Python DNS, connect or sendto attempts")
        finally:
            w.engine.ai.unload()
            w.voice.rec.model = w.voice.rec.spk = w.voice.rec.extractor = None
            w.close()
            app.processEvents()


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--archive", type=Path)
    models = parser.add_mutually_exclusive_group()
    models.add_argument("--llm", type=Path)
    models.add_argument(
        "--import-gguf", type=Path, help="Import and select the pinned Qwen3 1.7B GGUF"
    )
    parser.add_argument(
        "--temp-dir",
        type=Path,
        help="Existing directory with enough space for a temporary copy",
    )
    args = parser.parse_args()
    check(args.archive, args.llm, import_gguf=args.import_gguf, temp_dir=args.temp_dir)
