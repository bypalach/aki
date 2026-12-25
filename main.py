"""AKI Windows entrypoint and frozen-binary diagnostics."""

import sys, os, traceback, tempfile, multiprocessing
import time
from contextlib import closing
from pathlib import Path


def check_phone_stop(w, client, token):
    """Exercise the live server against a timed scenario in the disposable DB."""
    from concurrent.futures import ThreadPoolExecutor
    import requests, threading, secrets

    service = w.mobile
    auth = {"Authorization": "Bearer " + token, "X-AKI-Request": secrets.token_hex(12)}
    phrase = "проверка остановки"
    w.scenarios.save(
        dict(
            name=phrase,
            phrases=[phrase],
            steps=["ждать 12", "таймер на пять минут"],
            condition="Всегда",
            reply="Готово",
            hotkey="",
        )
    )
    started = threading.Event()
    wait = w.engine.wait

    def observe(seconds):
        started.set()
        return wait(seconds)

    def run():
        with requests.Session() as second:
            second.trust_env = False
            second.verify = client.verify
            return second.post(
                service.url + "/command", data=phrase.encode(), headers=auth, timeout=15
            )

    w.engine.wait = observe
    before = w.db.rows("alarm")
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(run)
            try:
                if not started.wait(6):
                    raise RuntimeError("No active phone scenario")
                client.post(
                    service.url + "/cancel", headers=auth, timeout=5
                ).raise_for_status()
                response = work.result(timeout=5)
                if (
                    response.json()["answer"] != "Отменено."
                    or w.db.rows("alarm") != before
                ):
                    raise RuntimeError("Phone command cancellation")
            finally:
                w.engine.cancel.set()
    finally:
        w.engine.wait = wait
    service.sessions.revoke(service.sessions.key(token))
    if client.post(service.url + "/status", headers=auth, timeout=5).status_code != 401:
        raise RuntimeError("Session revocation")


def smoke(app, output, models=None):
    from aki.ui import Window, PAGES
    from aki.storage import Store
    from aki.profile import unit
    from aki.voice import vad
    import numpy as np

    def log(s):
        with output.open("a", encoding="utf-8") as f:
            print(s, file=f)

    workspace = None
    if "--check-dir" in sys.argv:
        from aki.models import local_directory

        workspace = local_directory(
            Path(sys.argv[sys.argv.index("--check-dir") + 1]).absolute()
        )
        if not workspace.is_dir():
            raise ValueError("Укажите существующую папку для временных данных.")
    with (
        tempfile.TemporaryDirectory(prefix="AKI-qa-", dir=workspace) as tmp,
        closing(Store(tmp)) as db,
    ):
        w = Window(db, boot=False)
        w.show()
        app.processEvents()
        for i in range(len(PAGES)):
            if i != 7:
                w.navigate(i)
        w.navigate(0)
        w.finish_transitions()
        w.core.t0 -= 5
        app.processEvents()
        if not w.grab().save(str(output.with_suffix(".png"))):
            raise RuntimeError("capture failed")
        if "--check-builtin" in sys.argv:
            from checks.builtin_voice import verify as verify_voice

            samples = verify_voice(app, w)
            log(
                f"OK offline default Russian voice / Baya / {samples} frames at 48 kHz / virtual output / no LLM"
            )
            w.dialog.clear()
        # Diagnostics must never play through the user's real speakers.
        db.set("speak", False)
        if w.engine.run("Посчитай 6 * 7") != "42":
            raise RuntimeError("router failed")
        timer_answer = w.engine.run("Таймер на одну минуту")
        if not timer_answer.startswith("Напомню") or len(db.rows("alarm")) != 1:
            raise RuntimeError("timer locale: " + timer_answer)
        log("OK Qt / SQLite / router / timer")
        from aki.youtube import nominative

        if nominative("Анны Ивановой") != "анна иванова":
            raise RuntimeError("Russian dictionary check failed")
        log("OK offline channel name morphology")
        if os.name == "nt":
            import win32crypt, win32gui, pycaw.pycaw, win32com.client  # noqa: F401

            for dim in (128, 256):
                for n in range(3):
                    w.profile.enroll(
                        np.ones(74000, dtype="f") * 0.1,
                        dict(spk_frames=350, spk=np.ones(dim)),
                    )
                    if dim == 256 and n < 2 and not w.profile.legacy():
                        raise RuntimeError("Interrupted voice upgrade")
                if not np.allclose(w.profile.load(), unit(np.ones(dim))):
                    raise RuntimeError("DPAPI round trip")
                if w.profile.legacy() != (dim == 128):
                    raise RuntimeError("Incorrect speaker backend")
            log("OK voice profile upgrade / DPAPI 128 to 256")
            w.profile.reset()
            from aki.conversation import Conversation

            db.set("keep_dialog", True)
            w.engine.chat.add(w.engine.chat.generation, "Тестовый вопрос", "Тестовый ответ")
            reopened = Conversation(db)
            if (
                not reopened.history
                or reopened.history[-1]["content"] != "Тестовый ответ"
            ):
                raise RuntimeError("DPAPI conversation")
            reopened.clear()
            db.set("keep_dialog", False)
            log("OK Win32 / DPAPI / protected context")
        import vosk, sherpa_onnx, llama_cpp, uvicorn  # noqa: F401
        import soxr, ctranslate2, faster_whisper, av, tokenizers  # noqa: F401
        log("Whisper CPU " + str(sorted(ctranslate2.get_supported_compute_types("cpu"))))

        if os.name == "nt":
            import sounddevice  # noqa: F401
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSession as Media,
            )
            import winrt.windows.foundation  # noqa: F401

            if not hasattr(Media, "try_play_async") or not hasattr(
                Media, "try_pause_async"
            ):
                raise RuntimeError("Missing WinRT media API")
            log("OK PyWinRT / media API imports")
        from aki import mobile

        if not Path(mobile.__file__).with_name("phone.html").exists():
            raise RuntimeError("phone.html")
        log("OK Vosk / Sherpa / llama.cpp / FastAPI")
        if "--check-panel" in sys.argv:
            import socket, requests

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            service = w.mobile
            try:
                code = service.start("127.0.0.1", port)
                with requests.Session() as client:
                    client.trust_env = False
                    client.verify = str(db.root / "phone-cert.pem")
                    page = client.get(service.url + "/", timeout=6)
                    if page.status_code != 200 or b'id="pair"' not in page.content:
                        raise RuntimeError("Missing mobile pairing page")
                    log("OK HTTPS / mobile HTML")
                    token = client.post(
                        service.url + "/pair", data=code, timeout=6
                    ).json()["token"]
                    reply = client.post(
                        service.url + "/command",
                        data="посчитай 7*6".encode(),
                        headers={"Authorization": "Bearer " + token},
                        timeout=6,
                    )
                    if reply.json()["answer"] != "42":
                        raise RuntimeError("panel response")
                    log("OK HTTPS / pairing / command")
                    check_phone_stop(w, client, token)
                    log("OK HTTPS / cancel scenario / revoke phone")
            finally:
                service.stop()
                if service.thread:
                    service.thread.join(5)
        if "--check-document" in sys.argv:
            from aki.documents import read_document

            document = Path(sys.argv[sys.argv.index("--check-document") + 1])
            sample = read_document(document)
            log(f"OK document / {document.suffix} / {len(sample)} characters")
        if "--check-long-wav" in sys.argv and "--check-giga" not in sys.argv:
            raise ValueError("--check-long-wav requires --check-giga")
        archive_options = ("--check-voice-pack", "--check-giga", "--check-gguf")
        if any(flag in sys.argv for flag in archive_options):
            from aki.models import GIGA, SPEECH_PACK

            for option in archive_options:
                if option not in sys.argv:
                    continue
                source = Path(sys.argv[sys.argv.index(option) + 1]).absolute()
                w.navigate(9)
                if option == "--check-voice-pack":
                    w.download(SPEECH_PACK, archive=source)
                elif option == "--check-giga":
                    if not models:
                        raise ValueError(
                            "Дополните --check-giga параметром --check-voice-pack или --check-models."
                        )
                    w.download(GIGA, archive=source)
                else:
                    w.download((), gguf=source)
                deadline = time.monotonic() + 300
                while w.downloading:
                    if time.monotonic() > deadline:
                        w.cancel_download.set()
                        raise RuntimeError("Import timed out")
                    app.processEvents()
                    time.sleep(0.01)
                if w.progress.value() != 100 or "SHA-256" not in w.model_status.text():
                    raise RuntimeError(w.model_status.text())
                if option == "--check-voice-pack":
                    models = w.voice.root
                    log("OK offline speech pack")
                elif option == "--check-giga":
                    if w.use_model.isHidden() or GIGA not in w.use_model.text():
                        raise RuntimeError("GigaAM model selection")
                    w.use_model.click()
                    if (
                        db.get("transcriber") != GIGA
                        or w.transcripts.rec.model is not None
                    ):
                        raise RuntimeError("GigaAM must load lazily")
                    log("OK offline GigaAM / selection / lazy load")
                else:
                    if w.use_model.isHidden() or "1.7B" not in w.use_model.text():
                        raise RuntimeError("Self-test needs the pinned Qwen3 1.7B GGUF")
                    w.use_model.click()
                    if db.get("llm") != "Qwen3 1.7B" or w.engine.ai.model is not None:
                        raise RuntimeError("GGUF selection")
                    log("OK offline GGUF / selection / lazy load")

        if "--check-live-models" in sys.argv:
            from aki.models import valid

            w.navigate(9)
            for key in ("Речь RU", "Qwen3 1.7B"):
                w.model_buttons[key].click()
                deadline = time.monotonic() + 1200
                while w.downloading:
                    if time.monotonic() > deadline:
                        w.cancel_download.set()
                        raise RuntimeError("Model transfer timed out")
                    app.processEvents()
                    time.sleep(0.01)
                if w.progress.value() != 100 or not valid(w.voice.root, key, full=True):
                    raise RuntimeError(w.model_status.text())
                if key == "Речь RU":
                    if not w.ru_checked:
                        raise RuntimeError("Vosk was not started")
                    w.voice.rec.decoder(False)
                    log(
                        "OK installed online Vosk / download / SHA-256 / extract / decoder"
                    )
                else:
                    w.use_model.click()
                    if db.get("llm") != key:
                        raise RuntimeError("Qwen3 selection failed")
                    log("OK installed online Qwen3 1.7B / SHA-256 / selected")

        if any(
            flag in sys.argv
            for flag in ("--check-llm", "--check-gguf", "--check-live-models")
        ):
            db.set("mode", "Экономичный")
            db.set("llm", "Qwen3 1.7B")
            brain = w.engine.ai
            if "--check-llm" in sys.argv:
                brain.models_root = Path(sys.argv[sys.argv.index("--check-llm") + 1])
            # Never operate the desktop or request a real user's confirmation in diagnostics.
            confirmed = []
            w.engine.confirm = lambda level, cmd: (
                confirmed.append((level, cmd)) or False
            )
            try:
                w.navigate(1)
                db.set("hard_mute", True)
                w.entry.setText("Переведи на английский слово радуга. Только перевод.")
                w.send()
                deadline = time.monotonic() + 450
                while w.busy:
                    if time.monotonic() > deadline:
                        w.stop_work()
                        raise RuntimeError("Qwen3 UI timeout")
                    app.processEvents()
                    time.sleep(0.01)
                reply = w.reply.text()
                if w.microphone != "off" or reply not in w.dialog.toPlainText():
                    raise RuntimeError("Missing chat reply with microphone off")
                if "rainbow" not in reply.lower():
                    raise RuntimeError(
                        "Qwen3 did not produce the expected translation: " + reply[:120]
                    )
                log(
                    "OK Qwen3 1.7B / translation / keyboard to Qt chat / microphone off"
                )
                reply = w.engine.run("Выполни покажи текущее время")
                if confirmed != [(1, "время")] or reply != "Отменено.":
                    raise RuntimeError(
                        "Qwen3 proposal: " + str(confirmed) + "/" + reply[:120]
                    )
                log("OK Qwen3 / structured action / refused")
            finally:
                brain.unload()
        import torch

        log("OK torch " + torch.__version__)
        if models:
            w.voice.root = w.voice.rec.root = Path(models)
            from aki.voice import resample

            audio = resample(
                w.voice.render("Аки, открой пожалуйста браузер и покажи погоду."), 24000
            )
            detector = vad(w.voice.root)
            for i in range(0, len(audio), 512):
                detector.accept_waveform(audio[i : i + 512])
            detector.flush()
            if detector.empty():
                raise RuntimeError("Silero VAD")
            result = w.voice.rec.decode(audio)
            if not result.get("text") or len(result.get("spk", [])) != 256:
                raise RuntimeError("ASR")
            log("OK Silero / VAD / ASR / speaker • WeSpeaker 256 • " + result["text"])
            if "--check-giga" in sys.argv:
                from aki.transcript_ui import Draft

                before = w.entry.text(), w.dialog.toPlainText(), db.rows("alarm")
                w.transcripts.from_mic(audio, result, w.voice.cancel)
                deadline = time.monotonic() + 120
                while w.transcripts.cancel is not None:
                    if time.monotonic() > deadline:
                        w.transcripts.stop()
                        raise RuntimeError("GigaAM recognition timed out")
                    app.processEvents()
                    time.sleep(0.01)
                editor = w.findChild(Draft)
                if editor is None:
                    raise RuntimeError("No GigaAM draft: " + w.notice.text())
                text = editor.editor.toPlainText()
                if not ("браузер" in text.casefold() and "погод" in text.casefold()):
                    raise RuntimeError("Unexpected dictation: " + text)
                editor.reject()
                if "--check-long-wav" in sys.argv:
                    from checks.long_wav import verify

                    verify(w.transcripts.rec, audio, db.root)
                    log("OK GigaAM / 300 s WAV / cancel / UTF-8 TXT")
                if (
                    before != (w.entry.text(), w.dialog.toPlainText(), db.rows("alarm"))
                    or w.busy
                ):
                    raise RuntimeError("Draft affected the command line, chat or timer")
                w.transcripts.rec.unload()
                log(
                    "OK Sherpa-ONNX GigaAM v4 / editable draft / no submission • "
                    + text
                )
        w.hide()
        w.floating.close()
    log("PASS")
    return 0


def main():
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    test = "--self-test" in sys.argv
    if test:
        output = Path(sys.argv[sys.argv.index("--self-test") + 1])
        output.write_text("AKI diagnostics\n", encoding="utf-8")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from PySide6.QtCore import QLockFile
        from aki.ui import Window
        from aki.art import STYLE
        from aki.storage import Store, home

        app = QApplication([sys.argv[0]])
        app.setStyle("Fusion")
        app.setStyleSheet(STYLE)
        app.setApplicationName("AKI")
        if test:
            return smoke(
                app,
                output,
                sys.argv[sys.argv.index("--check-models") + 1]
                if "--check-models" in sys.argv
                else None,
            )
        root = home()
        root.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(root / "desktop.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(50):
            QMessageBox.information(
                None, "AKI", "AKI уже запущен. Проверьте системный трей."
            )
            return 0
        w = Window(Store(root))
        w.show()
        try:
            return app.exec()
        finally:
            # System shutdown and a direct QApplication.quit may skip closeEvent.
            w.quitting = True
            w.voice.stop()
            w.voice.mute()
            w.transcripts.stop()
    except Exception:
        if test:
            with output.open("a", encoding="utf-8") as f:
                traceback.print_exc(file=f)
            return 1
        raise


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
