"""Standalone acceptance test. Deny DNS and outbound sockets in this Python process."""

import os
import sys
import time
from argparse import ArgumentParser
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock


def check(archive=None, llm=None, *, import_gguf=None, temp_dir=None, giga=None):
    if giga and not archive:
        raise ValueError("--giga requires --archive")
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

    from aki.art import STYLE
    from aki.models import GIGA, SPEECH_PACK, valid
    from aki.storage import Store
    from aki.ui import Window

    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    with (
        TemporaryDirectory(prefix="Тест Аки ", dir=temp_dir) as tmp,
        closing(Store(Path(tmp).resolve(strict=True))) as db,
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
                import numpy as np

                from aki.voice import resample, vad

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
                if giga:
                    import wave
                    from unittest.mock import patch

                    from aki.transcript_ui import Draft

                    # Exercise the WAV button with an imperative phrase. Only
                    # the native file chooser and desktop actions are doubles.
                    w.engine.desktop = Mock()
                    w.download(GIGA, archive=giga)
                    until(lambda: not w.downloading, 300)
                    if not valid(voice.root, GIGA, full=True) or w.use_model.isHidden():
                        raise ValueError(w.model_status.text())
                    w.use_model.click()
                    assert (
                        db.get("transcriber") == GIGA
                        and w.transcripts.rec.model is None
                    )
                    path = db.root / "Голосовая команда.wav"
                    stereo = np.repeat(audio, 3)[:, None].repeat(2, axis=1)
                    with wave.open(str(path), "wb") as out:
                        out.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                        out.writeframes(
                            (np.clip(stereo, -1, 1) * 32767).astype("<i2").tobytes()
                        )
                    before = w.entry.text(), w.dialog.toPlainText(), db.rows("alarm")
                    w.resize(740, 470)
                    w.navigate(1)
                    with patch(
                        "aki.transcript_ui.QFileDialog.getOpenFileName",
                        return_value=(str(path), ""),
                    ):
                        w.transcripts.wav.click()
                        assert w.transcripts.cancel is not None
                        w.stop_work()
                        until(lambda: w.transcripts.cancel is None, 120)
                        assert (
                            w.findChild(Draft) is None and w.transcripts.wav.isEnabled()
                        )
                        w.transcripts.wav.click()
                        until(lambda: w.transcripts.cancel is None, 120)
                    draft = w.findChild(Draft)
                    if draft is None:
                        raise RuntimeError(w.notice.text())
                    text = draft.editor.toPlainText()
                    assert "открой" in text.casefold(), text
                    assert draft.isVisible() and draft.width() <= w.width()
                    assert before == (
                        w.entry.text(),
                        w.dialog.toPlainText(),
                        db.rows("alarm"),
                    )
                    assert not w.engine.desktop.mock_calls and not w.busy
                    draft.reject()
                    w.transcripts.rec.unload()
                    print(
                        "PASS offline GigaAM / stereo 48 kHz / cancel and retry / draft only",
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
    parser.add_argument(
        "--giga", type=Path, help="Pinned GigaAM tar.bz2, requires --archive"
    )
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
    check(
        args.archive,
        args.llm,
        import_gguf=args.import_gguf,
        temp_dir=args.temp_dir,
        giga=args.giga,
    )
