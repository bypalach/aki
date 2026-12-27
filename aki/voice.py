"""Offline audio processing. No audio files are created during recognition."""

import hashlib, json, os, threading, time, re, wave
import numpy as np
from contextlib import ExitStack, contextmanager
from .speech.capture import Capture, Stats
from .speech.filters import PlaybackReference, FilterChain
from .speech.lab import mono
from .audio_status import Issue, InputError, inventory, classify, denied, audio_session
from .models import CAT, model_root, valid
from .russian import spoken
from .offline import package_path
from .profile import Profile, VoiceError, WESPEAKER_DIM, broadband_noise


def output_driver():
    import sounddevice

    return sounddevice


def devices(*, refresh=False):
    import sounddevice as sd

    return inventory(sd, refresh)


def selected_device(db, sd, direction):
    """Fail closed if a hotplug changed the meaning of a stored PortAudio index."""
    if direction == "input" and denied():
        raise InputError(Issue.DENIED)
    index = db.get(direction)
    expected = db.get(direction + "_name")
    try:
        data = sd.query_devices(index, direction)
    except Exception as exc:
        if direction == "input":
            raise InputError(classify(exc, Issue.MISSING)) from exc
        what = "выход звука"
        raise ValueError(
            f"Не найден {what}. Выберите устройство в разделе «Голос» и проверьте параметры звука Windows."
        ) from exc
    if direction == "input" and data.get("max_input_channels", 1) == 0:
        raise InputError(Issue.MISSING)
    if index is not None and expected and data["name"] != expected:
        if direction == "input":
            raise InputError(Issue.CHANGED)
        raise ValueError(
            "Устройство изменилось. Выберите его заново в разделе «Голос»."
        )
    rate = int(data["default_samplerate"])
    if rate < 8000:
        raise ValueError("Проверьте частоту устройства в параметрах звука Windows.")
    return index, rate


def microphone(sd, device, rate, block, callback=None):
    """Open the selected endpoint, including stereo-only Windows drivers."""
    for channels in (1, 2):
        try:
            return sd.InputStream(
                device=device,
                samplerate=rate,
                channels=channels,
                dtype="float32",
                blocksize=block,
                callback=callback,
            )
        except Exception as exc:
            issue = classify(exc)
            if channels == 2 or issue in (Issue.MISSING, Issue.DENIED):
                raise InputError(issue) from exc


@contextmanager
def input_stream(sd, device, rate, block=None, capture=None):
    with ExitStack() as stack:
        try:
            stream = (
                microphone(
                    sd, device, rate, block, capture.callback if capture else None
                )
                if block
                else sd.InputStream(
                    device=device, samplerate=rate, channels=1, dtype="int16"
                )
            )
            opened = stack.enter_context(stream)
        except Exception as exc:
            raise InputError(classify(exc)) from exc
        yield capture or opened


def read_input(stream, block):
    try:
        return stream.read(block)
    except Exception as exc:
        raise InputError(classify(exc)) from exc


def resample(x, rate, target=16000):
    import soxr

    return soxr.resample(np.asarray(x, dtype="f"), rate, target)


def level_percent(peak):
    return max(0, min(100, round(100 + 100 / 3 * np.log10(max(1e-6, peak)))))


def spectrum(x):
    bins = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=512))[:192]
    return np.clip(np.sqrt(bins.reshape(32, 6).mean(axis=1) / 3), 0, 1).tolist()


DEFAULT_PAUSE_MS = 650


def vad(root, pause_ms=DEFAULT_PAUSE_MS, *, minimum=250):
    import sherpa_onnx as so

    p = root / "vad.onnx"
    if not valid(root, "Silero VAD", full=True):
        raise ValueError("Проверьте Silero VAD в разделе моделей.")
    c = so.VadModelConfig()
    c.silero_vad.model = str(p)
    c.silero_vad.min_silence_duration = pause_ms / 1000
    c.silero_vad.min_speech_duration = minimum / 1000
    c.silero_vad.max_speech_duration = 14
    c.sample_rate = 16000
    return so.VoiceActivityDetector(c, buffer_size_in_seconds=25)


def vosk_path(directory):
    """Use UTF-8 in the packaged process and a verified 8.3 alias for legacy runtimes."""
    text = str(directory)
    if os.name != "nt" or text.isascii():
        return text

    import ctypes
    import win32api

    if ctypes.windll.kernel32.GetACP() == 65001:
        return text
    # Vosk encodes the path as UTF-8 even when the DLL uses the active ANSI code
    # page. Never let it choose a different directory via a lossy conversion.
    try:
        alias = win32api.GetShortPathName(text)
        if alias.isascii() and directory.samefile(alias):
            return alias
    except (OSError, win32api.error):
        pass
    try:
        relative = os.path.relpath(directory)
        if relative.isascii() and directory.samefile(relative):
            return relative
    except (OSError, ValueError):
        pass
    raise ValueError(
        "Vosk не может открыть путь с кириллицей в этом окружении. "
        "Используйте AKI.exe или выберите папку моделей с латинскими буквами."
    )


class Recognizer:
    def __init__(self, root):
        self.root = root
        self.guard = threading.Lock()
        self.model = None
        self.spk = None
        self.extractor = None

    def decoder(self, with_speaker):
        import vosk

        with self.guard:
            if self.model is None:
                if not valid(self.root, "Речь RU", full=True):
                    raise ValueError("Проверьте «Речь RU» в разделе моделей.")
                vosk.SetLogLevel(-1)
                self.model = vosk.Model(vosk_path(self.root / CAT["Речь RU"].file))
            if not with_speaker:
                return vosk.KaldiRecognizer(self.model, 16000)
            if self.spk is None:
                if not valid(self.root, "Диктор Vosk", full=True):
                    raise ValueError("Проверьте «Диктор Vosk» в разделе моделей.")
                self.spk = vosk.SpkModel(vosk_path(self.root / CAT["Диктор Vosk"].file))
            return vosk.KaldiRecognizer(self.model, 16000, self.spk)

    def embed(self, x, result, *, frames=None):
        """Attach a WeSpeaker vector to one decoded, 16 kHz utterance under guard."""
        words = result.get("result", [])
        # As with the legacy Vosk backend, count speech in 10 ms frames.
        # Leading/trailing silence must not qualify a very short recording.
        frames = (
            frames
            if frames is not None
            else min(
                len(x) // 160,
                round(100 * sum(max(0, w["end"] - w["start"]) for w in words)),
            )
        )
        if frames < 65:
            return
        if self.extractor is None:
            if not valid(self.root, "Диктор", full=True):
                raise ValueError("Проверьте «Диктор» в разделе моделей.")
            import sherpa_onnx as so

            cfg = so.SpeakerEmbeddingExtractorConfig(
                model=str(self.root / CAT["Диктор"].file),
                num_threads=1,
                provider="cpu",
                debug=False,
            )
            if not cfg.validate():
                raise ValueError("Не удалось настроить WeSpeaker.")
            extractor = so.SpeakerEmbeddingExtractor(cfg)
            if extractor.dim != WESPEAKER_DIM:
                raise ValueError("Неверная размерность модели диктора.")
            self.extractor = extractor
        stream = self.extractor.create_stream()
        stream.accept_waveform(
            sample_rate=16000, waveform=np.ascontiguousarray(x, dtype=np.float32)
        )
        stream.input_finished()
        if self.extractor.is_ready(stream):
            result["spk"] = self.extractor.compute(stream)
            result["spk_frames"] = frames

    def identify(self, x, result, *, enrollment, frames=None):
        """Called under guard with either Vosk word times or active-frame count."""
        self.embed(x, result, frames=frames)
        if "spk" not in result:
            return
        result["broadband"] = broadband_noise(x)
        if enrollment:
            # Keep only embeddings of the original and a 15 dB SNR variant.
            level = float(np.sqrt(np.mean(x * x))) / (10 ** (15 / 20))
            noise = np.random.default_rng(3021).normal(0, level, size=len(x))
            alternate = {"result": result.get("result", [])}
            self.embed(np.clip(x + noise.astype("f"), -1, 1), alternate, frames=frames)
            if "spk" not in alternate:
                raise ValueError("Не удалось проверить образец. Повторите.")
            result["spk_noise"] = alternate["spk"]

    def decode(
        self,
        x,
        *,
        check_name=True,
        legacy=False,
        enrollment=False,
        identify=True,
        speaker_audio=None,
    ):
        r = self.decoder(legacy)
        with self.guard:
            r.SetWords(True)
            pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
            r.AcceptWaveform(pcm)
            result = json.loads(r.FinalResult())
            if not legacy and identify:
                x = x if speaker_audio is None else speaker_audio
                self.identify(x, result, enrollment=enrollment)
            if check_name:
                self.resolve_name(result, pcm)
                if not enrollment:
                    from .discord_speech import discord_command

                    corrected = discord_command(self.model, result, pcm)
                    if corrected:
                        result["discord_command"] = corrected
            return result

    def resolve_name(self, result, pcm):
        """Recheck only an ambiguous leading name, never arbitrary words in a reply."""
        words = result.get("result", [])
        if not words:
            return
        index = 1 if words[0]["word"] in ("слушай", "эй") else 0
        if len(words) <= index:
            return
        target = words[index]
        if len(words) == index + 1:
            self.isolated_name(result, pcm, target)
            return
        if target["word"] == "аки" and target["conf"] >= 0.77:
            return
        if target["word"] not in ("оки", "окей", "аки") and not (
            index and target["word"] == "маки"
        ):
            return
        start, end = target.get("start"), target.get("end")
        if not (
            type(start) in (int, float)
            and type(end) in (int, float)
            and 0 <= start < end <= len(pcm) / 32000
        ):
            return
        if target["word"] in ("оки", "окей"):
            score = self.aligned_name(pcm, target)
            if not score and not index and start < 0.09:
                # VAD can start its segment on the very first vowel. Restore
                # only missing left context with silence, never previous audio.
                # Repeat both competing grammars, keeping the original end.
                score = self.aligned_name(pcm, target, pad_left=True)
            if score:
                target.update(word="аки", conf=score)
                result["text"] = " ".join(z["word"] for z in words)
                return
        import vosk

        # "Окей" and [unk] must compete with the wake word in both windows.
        grammar = json.dumps(
            ["аки", "эй аки", "слушай аки", "окей", "[unk]"], ensure_ascii=False
        )
        onset = max(0, round((target["start"] - 0.09) * 16000))
        short_end = round((target["end"] + 0.05) * 16000)
        for end, threshold in (
            (onset + 14000, 0.85 if index else 0.75),
            (short_end, 0.90),
        ):
            wake = vosk.KaldiRecognizer(self.model, 16000, grammar)
            wake.SetWords(True)
            wake.AcceptWaveform(pcm[2 * onset : 2 * end])
            candidates = json.loads(wake.FinalResult()).get("result", [])
            word = next(
                (w for w in candidates if w["word"] != "[unk]" and w["start"] <= 0.22),
                None,
            )
            if word and word["word"] == "аки" and word["conf"] >= threshold:
                target.update(word="аки", conf=word["conf"])
                result["text"] = " ".join(z["word"] for z in words)
                return
            if word and word["word"] == "окей" and word["conf"] >= 0.95:
                return
            if short_end >= onset + 14000:
                return

    def aligned_name(self, pcm, target, *, pad_left=False):
        """Resolve a disputed first word without feeding the command into the decoder."""
        import vosk

        start, end = target.get("start"), target.get("end")
        if start is None or end is None or not 0 <= start < end <= len(pcm) / 32000:
            return 0
        onset = round(start * 16000) - 1440
        begin = max(0, onset)
        missing = max(0, -onset) if pad_left else 0
        # Even 50 ms of the next word can change the decision. Keep the aligned
        # speech and flush with silence instead. Both decodes must agree, with
        # "окей" and unknown speech allowed in each grammar.
        clip = (
            bytes(2 * missing) + pcm[2 * begin : 2 * round(end * 16000)] + bytes(3600)
        )
        score = 1.0
        for lead, grammar in (
            (
                3200,
                [
                    "аки",
                    "окей",
                    "маки",
                    "таки",
                    "паки",
                    "а как",
                    "какие",
                    "пока",
                    "[unk]",
                ],
            ),
            (0, ["аки", "эй аки", "слушай аки", "окей", "[unk]"]),
        ):
            wake = vosk.KaldiRecognizer(
                self.model, 16000, json.dumps(grammar, ensure_ascii=False)
            )
            wake.SetWords(True)
            wake.AcceptWaveform(bytes(lead) + clip)
            candidate = json.loads(wake.FinalResult())
            words = candidate.get("result", [])
            if (
                candidate.get("text") != "аки"
                or len(words) != 1
                or words[0].get("word") != "аки"
                or not 0.90 <= words[0].get("conf", 0) <= 1
            ):
                return 0
            score = min(score, words[0]["conf"])
        return score

    def isolated_name(self, result, pcm, target):
        """Require acoustic evidence for an isolated wake, not a text alias for OK."""
        if target["word"] not in ("оки", "окей", "аки") or len(pcm) > 64000:
            return
        import vosk

        grammar = [
            "аки",
            "окей",
            "маки",
            "а как",
            "пока",
            "эй аки",
            "слушай аки",
            "[unk]",
        ]
        wake = vosk.KaldiRecognizer(
            self.model, 16000, json.dumps(grammar, ensure_ascii=False)
        )
        wake.SetWords(True)
        wake.AcceptWaveform(pcm)
        candidate = json.loads(wake.FinalResult())
        words = candidate.get("result", [])
        if (
            candidate.get("text") in ("аки", "эй аки", "слушай аки")
            and words
            and all(w.get("conf", 0) >= 0.90 for w in words)
        ):
            result.update(text=candidate["text"], result=words)

    def transcribe(self, path, *, cancel=None, progress=None):
        with wave.open(str(path), "rb") as f:
            if f.getsampwidth() != 2 or f.getnchannels() not in (1, 2):
                raise ValueError("Нужен WAV PCM16.")
            rate = f.getframerate()
            if not 8000 <= rate <= 96000:
                raise ValueError("Частота должна быть от 8 до 96 кГц.")
            # Keep the same decoder across buffers, flushing only at ASR endpoints.
            # This is data processing. A transcript never reaches the command router.
            parts = []
            recognizer = self.decoder(False)
            total = f.getnframes()
            while data := f.readframes(rate // 4):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("Расшифровка остановлена.")
                x = (
                    np.frombuffer(data, "<i2")
                    .reshape(-1, f.getnchannels())
                    .mean(axis=1)
                    / 32768
                )
                pcm = (
                    (np.clip(resample(x, rate), -1, 1) * 32767).astype("<i2").tobytes()
                )
                if recognizer.AcceptWaveform(pcm):
                    parts.append(json.loads(recognizer.Result()).get("text", ""))
                if progress and total:
                    progress(f.tell(), total)
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Расшифровка остановлена.")
            if f.tell() != total:
                raise ValueError("Файл WAV обрывается. Проверьте запись.")
            parts.append(json.loads(recognizer.FinalResult()).get("text", ""))
            return " ".join(filter(None, parts)) or "Речь не обнаружена."


FOLLOWUP_SECONDS = 6
REQUEST_SECONDS = 18


class Voice:
    def __init__(self, db, notify, meter, heard, *, output_meter=None):
        self.db, self.notify, self.meter, self.heard = db, notify, meter, heard
        self.output_meter = output_meter
        self.visualize_input = True
        self.root = model_root(db)
        self.rec = Recognizer(self.root)
        from .speech.backends import Pool

        self.pool = Pool(self.root, self.rec, db)
        self.game = False
        self.dialog_until = 0
        self.profile = Profile(db)
        self.cancel = threading.Event()
        self.input_lost = threading.Event()
        self.capture = None
        self.playing = threading.Event()
        self.speech_lock = threading.Lock()
        self._grants = threading.Lock()
        self.epoch = 0
        self.synth = None
        self.builtin = package_path(CAT["Silero TTS"].file)
        self.stats = Stats()
        self.reference = PlaybackReference()
        self.dialog_start = 0
        self.last_speech = 0
        self.manual_start = self.manual_until = 0

    def stop(self, *, manual=False):
        # The command engine's silence action relies on a falsey return.
        self.begin_turn(manual=manual)

    def begin_turn(self, *, manual=False):
        """Cancel the previous turn and snapshot its successor under one lock."""
        with self._grants:
            self.epoch += 1
            ticket = self.epoch, self.input_lost
            self.manual_start = time.monotonic() if manual else 0
            self.manual_until = self.manual_start + 12 if manual else 0
            self.dialog_until = 0
        self.pool.cancel()
        self.reference.clear()
        return ticket

    def mute(self):
        with self._grants:
            self.cancel.set()
            self.manual_until = self.dialog_until = 0
        self.pool.cancel()
        self.reference.clear()

    def input_missing(self):
        """Revoke this stream immediately, keeping playback and reconnect alive."""
        with self._grants:
            self.input_lost.set()
            self.manual_until = self.dialog_until = 0

    def _take_grant(self, epoch, began, captured_at):
        """Bind one shortcut or dialogue invitation to one complete segment."""
        with self._grants:
            if epoch != self.epoch or self.cancel.is_set() or self.input_lost.is_set():
                return None
            # A delayed driver callback can carry the new epoch even though
            # its ADC timestamp predates the shortcut. Keep the grant intact.
            if self.manual_until and began < self.manual_start:
                return None
            manual, self.manual_until = self.manual_until, 0
            if captured_at < manual:
                return "once"
            if self.dialog_start <= began < self.dialog_until:
                self.dialog_until = 0
                return "dialog"
            return "continuous"

    def start(self, mode="once"):
        if self.capture and self.capture.is_alive():
            raise ValueError("Сначала остановите микрофон.")
        self.stop()
        self.cancel = threading.Event()
        self.capture = threading.Thread(
            target=self.run_capture, args=(mode,), daemon=False
        )
        self.capture.start()

    def speaker_model(self, mode):
        if mode == "wake_test":
            return None
        if mode not in ("enroll", "probe") and not self.db.get("verify", True):
            return None
        if mode != "enroll" and self.profile.legacy():
            return "Диктор Vosk"
        return "Диктор"

    def primary(self, mode):
        from .models import GIGA
        from .speech.recognition import select

        if self.speaker_model(mode) == "Диктор Vosk":
            return "vosk"
        if mode == "draft":
            return "giga" if self.db.get("transcriber") == GIGA else "vosk"
        return select(self.db, self.pool.available(), self.game)

    def recognize(self, x, mode="once", *, speaker_audio=None):
        from .speech.recognition import alternative, backup, voiced_frames
        from .dictation import check_cancelled

        ticket = self.pool.ticket
        limited = self.game or self.db.get("mode") in ("Экономичный", "Игровой")
        self.pool.limited = limited
        key = self.primary(mode)
        # Never replace the legacy identity model, or route a draft as a command.
        fixed = mode == "draft" or self.speaker_model(mode) == "Диктор Vosk"
        other = None if fixed else backup(self.db, self.pool.available(), key)

        def read(engine):
            check_cancelled(ticket)
            from .speech.performance import decoding_priority

            with decoding_priority(limited):
                if engine == "vosk":
                    result = self.pool.command(self.vosk_read, x, mode, speaker_audio)
                elif mode == "draft":
                    # Only collect evidence here. After owner verification the
                    # draft worker decodes this same audio once, verbatim.
                    result = {"backend": engine}
                    if self.db.get("verify", True):
                        with self.rec.guard:
                            self.rec.identify(
                                x, result, enrollment=False, frames=voiced_frames(x)
                            )
                else:
                    result = alternative(self, engine, x, mode, speaker_audio)
            check_cancelled(ticket)
            return result

        empty = None
        try:
            first = read(key)
            if first.get("text") or not other or voiced_frames(x) < 10:
                return first
            empty = first
        except InterruptedError:
            raise
        except Exception:
            if not other:
                raise
        check_cancelled(ticket)
        self.notify("voice_step", "STT_FALLBACK")
        try:
            result = read(other)
        except InterruptedError:
            raise
        except Exception:
            check_cancelled(ticket)
            if empty is None:
                raise
            return empty
        if empty is not None and result.get("text"):
            # One model abstained. A second transcript is a proposal only.
            result["confirm_only"] = True
        return result

    def vosk_read(self, x, mode, speaker_audio=None):
        if mode == "wake_test":
            return self.rec.decode(x, identify=False)
        if mode == "enroll":
            return self.rec.decode(x, enrollment=True)
        if mode != "probe" and not self.db.get("verify", True):
            # No profile read, legacy dependency or embedding in explicit any-voice mode.
            return self.rec.decode(x, check_name=mode != "draft", identify=False)
        if mode == "draft":
            return self.rec.decode(
                x, check_name=False, legacy=self.speaker_model(mode) == "Диктор Vosk"
            )
        if self.speaker_model(mode) == "Диктор Vosk":
            return self.rec.decode(x, legacy=True)
        return (
            self.rec.decode(x)
            if speaker_audio is None
            else self.rec.decode(x, speaker_audio=speaker_audio)
        )

    def speech_detector(self, mode):
        # Calibration and enrollment keep the original segment boundaries.
        if mode == "level":
            return None
        delay = self.db.get("command_pause_ms", DEFAULT_PAUSE_MS)
        if (
            mode in ("continuous", "once", "probe", "wake_test")
            and type(delay) is int
            and 450 <= delay <= 1500
            and delay != DEFAULT_PAUSE_MS
        ):
            return vad(self.root, delay)
        return vad(self.root)

    def playback_active(self):
        return self.playing.is_set() or time.monotonic() - self.last_speech < 0.4

    def run_capture(self, mode):
        # Refresh PortAudio only outside audio_session. Never retry a privacy
        # denial or switch from an explicitly selected endpoint to another.
        try:
            delay = 0
            while not self.cancel.is_set():
                if self.cancel.wait(delay):
                    break
                if delay:
                    if denied() or self.db.get("hard_mute", False):
                        break
                    try:
                        available = devices(refresh=True)
                    except Exception as exc:
                        issue = classify(exc)
                        self.notify("mic_issue", issue)
                        if issue == Issue.DENIED:
                            break
                        delay = 4
                        continue
                    if available is None:
                        continue
                    if not any(row[2] for row in available):
                        delay = 4
                        continue
                retry = self.listen(mode, buffered=True)
                if not retry or mode != "continuous":
                    break
                delay = min(4, 2 * delay or 1)
        finally:
            self.notify("mic", "off")

    @audio_session()
    def listen(self, mode, *, buffered=False):
        # A broken input revokes this stream's pending requests, without
        # cancelling TTS or the outer capture loop's reconnect ticket.
        with self._grants:
            self.input_lost = input_lost = threading.Event()
        # Windows can signal removal before PortAudio returns an error.
        input_issue = Issue.MISSING
        try:
            import sounddevice as sd

            streaming = buffered and mode in ("continuous", "once", "wake_test")
            if streaming:
                from .speech.endpoint import Endpoint

                base = vad(self.root, 330, minimum=self.db.get("min_voice_ms", 160))
                detector = Endpoint(base, self.db, self.stats, self.notify, mode)
            else:
                detector = self.speech_detector(mode)
            if self.cancel.is_set():
                return
            device, rate = selected_device(self.db, sd, "input")
            block = round(rate * 512 / 16000)
            capture = (
                Capture(
                    rate,
                    lambda: self.epoch,
                    self.cancel,
                    self.stats,
                    playback=self.playback_active,
                )
                if buffered and mode != "level"
                else None
            )
            filters = FilterChain(self.db, self.reference)
            with ExitStack() as stack:
                stream = stack.enter_context(
                    input_stream(sd, device, rate, block, capture)
                )
                self.notify("mic", mode)
                if mode == "level":
                    return self.check_input(stream, rate, block)
                start = time.monotonic()
                until = start + REQUEST_SECONDS
                follow_until = 0
                confirm_next = False
                command_input = mode in ("once", "continuous")
                segment_epoch = self.epoch
                signal = False
                quiet = False
                blocks = 0
                overlap = False
                gap_reported = False

                def observe(x, speaking):
                    nonlocal blocks, signal, quiet
                    if self.visualize_input:
                        self.meter(spectrum(x))
                    if not speaking and mode in (
                        "once",
                        "continuous",
                        "probe",
                        "wake_test",
                    ):
                        peak = float(np.max(np.abs(x)))
                        if blocks % 4 == 0:
                            self.notify("input_level", level_percent(peak))
                        blocks += 1
                        if not signal and peak >= 0.003:
                            signal = True
                            self.notify("voice_step", "SIGNAL")
                        elif not signal and not quiet and time.monotonic() - start > 2:
                            quiet = True
                            self.notify("voice_step", "SILENCE")

                pump = None
                from .speech.capture import Ring

                if streaming and isinstance(detector.ring, Ring):
                    from .speech.pipeline import SegmentPump

                    def read_frame():
                        nonlocal input_issue
                        try:
                            return read_input(stream, block)
                        except InputError as exc:
                            # The decoder can still be busy while the pump
                            # queues the driver error for the capture loop.
                            if not stopping.is_set():
                                input_issue = exc.issue
                                input_lost.set()
                            raise

                    pump = SegmentPump(
                        capture, detector, filters, observe, read_frame, mode
                    )
                    stopping = pump.stop
                    stack.enter_context(pump)
                while not self.cancel.is_set():
                    if input_lost.is_set():
                        raise InputError(input_issue)
                    now = time.monotonic()
                    # A hotkey starts a new request. Discard any earlier VAD
                    # state and audio queued by the driver during decoding.
                    changed = command_input and segment_epoch != self.epoch
                    if changed or (follow_until and now >= follow_until):
                        segment_epoch = self.epoch
                        if not pump:
                            detector.reset()
                            filters.reset()
                        elif not changed:
                            pump.reset()
                        if follow_until:
                            follow_until = 0
                            self.notify("voice_step", "EXPIRED")
                        if mode == "once":
                            break
                        if changed and now < self.manual_until:
                            queued = getattr(stream, "read_available", 0)
                            if type(queued) is int and queued > 0:
                                read_input(stream, queued)
                                continue
                    if mode != "continuous" and now > until:
                        raise VoiceError(
                            "NO_SPEECH" if signal else "SILENCE",
                            "Не услышал речь. Проверьте выбранный микрофон и уровень сигнала.",
                        )
                    if pump:
                        packet = pump.next()
                        # A loss during next() invalidates even a complete packet.
                        if packet is None or input_lost.is_set():
                            continue
                        if segment_epoch != self.epoch:
                            if mode == "once":
                                break
                            if follow_until:
                                self.notify("voice_step", "EXPIRED")
                            follow_until = 0
                            segment_epoch = self.epoch
                        if packet.epoch != segment_epoch:
                            continue
                        speaking, overflow = packet.speaking, packet.gap
                    else:
                        x, overflow = read_input(stream, block)
                        if input_lost.is_set() or (
                            command_input and segment_epoch != self.epoch
                        ):
                            continue
                        speaking = (
                            capture.speaking if capture else self.playback_active()
                        )
                    if overflow or speaking != overlap:
                        if not pump:
                            detector.reset()
                            filters.reset()
                        overlap = speaking
                        if overflow:
                            with self._grants:
                                if segment_epoch == self.epoch:
                                    self.dialog_until = self.manual_until = 0
                        if follow_until:
                            self.notify("voice_step", "EXPIRED")
                        if (
                            overflow
                            and command_input
                            and not speaking
                            and (follow_until or not gap_reported)
                        ):
                            self.notify("voice_step", "INPUT_GAP")
                            gap_reported = True
                        if follow_until:
                            follow_until = 0
                            if mode == "once":
                                break
                        if overflow or not pump:
                            continue
                    if pump:
                        segment = packet.segment
                    else:
                        if speaking and mode != "continuous":
                            continue
                        x = x[:, 0] if capture else resample(mono(x), rate)[:512]
                        if capture:
                            x = filters.process(x, capture.frame_start, speaking)
                        observe(x, speaking)
                        if streaming:
                            detector.suppress = speaking
                        detector.accept_waveform(x)
                        segment = None if detector.empty() else detector.front
                        if segment is not None:
                            detector.pop()
                    if segment is not None:
                        self.stats.segment += 1
                        from .speech.endpoint import Segment

                        live = streaming and isinstance(segment, Segment)
                        hit = streaming and segment.hit
                        only_wake = streaming and getattr(segment, "only_wake", False)
                        audio = np.asarray(segment.samples, dtype="f").copy()
                        if self.cancel.is_set():
                            break
                        # The six seconds are for the completed VAD segment,
                        # not for the CPU time spent decoding it. A blocked
                        # driver may return its last block after the deadline.
                        if follow_until and time.monotonic() >= follow_until:
                            # The loop head expires the wake and resets VAD.
                            continue
                        started = time.monotonic()
                        began = packet.began if pump else started
                        captured_at = (
                            packet.stamp
                            if pump
                            else capture.stamp
                            if capture
                            else started
                        )
                        # Claim before ASR. A failed or interrupted segment
                        # consumes its invitation, never the next shortcut.
                        source = mode
                        if follow_until:
                            source = "followup"
                            follow_until = 0
                        elif mode == "continuous" and not speaking:
                            source = self._take_grant(segment_epoch, began, captured_at)
                            if source is None:
                                continue
                        if not speaking and mode in (
                            "once",
                            "continuous",
                            "probe",
                            "wake_test",
                        ):
                            self.notify("voice_step", "ASR")
                        try:
                            if live:
                                result = self.recognize(
                                    audio, mode, speaker_audio=segment.speaker_samples()
                                )
                            else:
                                result = self.recognize(audio, mode)
                        except InterruptedError:
                            if self.cancel.is_set() or mode != "continuous":
                                break
                            continue
                        except Exception:
                            if mode != "continuous":
                                raise
                            if segment_epoch != self.epoch or self.cancel.is_set():
                                continue
                            self.notify("voice_step", "ASR_FAIL")
                            continue
                        if self.cancel.is_set():
                            break
                        if command_input and (
                            segment_epoch != self.epoch or input_lost.is_set()
                        ):
                            continue
                        if live and segment.confirm_only:
                            result["confirm_only"] = True
                        if live and hit:
                            result["wake_score"] = segment.score
                        if only_wake:
                            result["only_wake"] = True
                        self.stats.latency_ms = 1000 * (time.monotonic() - started)
                        if hit and not speaking:
                            result["acoustic_wake"] = True
                        # Carry the same absolute budget through verification,
                        # Qt delivery and the optional second recognition pass.
                        expires = captured_at + REQUEST_SECONDS
                        if command_input:
                            if source == "followup":
                                expires = min(expires, until)
                            result["request_deadline"] = expires
                            result["request_epoch"] = segment_epoch
                            result["input_lost"] = input_lost
                        if (capture or command_input) and time.monotonic() >= expires:
                            self.notify("voice_step", "ASR_TIMEOUT")
                            if mode != "continuous":
                                break
                            continue
                        # Playback can start after VAD, while recognition runs.
                        # Data-only captures must keep their original destination.
                        if mode in ("once", "continuous") and (
                            overlap
                            or self.playing.is_set()
                            or time.monotonic() - self.last_speech < 0.4
                        ):
                            if " ".join(
                                result.get("text", "")
                                .lower()
                                .replace(",", " ")
                                .strip(" .?!")
                                .split()
                            ) in (
                                "аки замолчи",
                                "аки стоп",
                                "аки подожди",
                                "нет я имел в виду другое",
                                "нет, я имел в виду другое",
                                "замолчи",
                                "эй аки замолчи",
                                "слушай аки замолчи",
                            ):
                                self.heard("interrupt", audio, result)
                        elif not self.cancel.is_set():
                            if source == "followup" and confirm_next:
                                result["confirm_only"] = True
                            confirm_next = False
                            if self.heard(source, audio, result) is True and mode in (
                                "continuous",
                                "once",
                            ):
                                confirm_next = result.get("confirm_next", False)
                                invited = time.monotonic()
                                follow_until = invited + FOLLOWUP_SECONDS
                                until = invited + REQUEST_SECONDS
                                continue
                        if mode != "continuous":
                            break
        except VoiceError as e:
            if not self.cancel.is_set():
                self.notify("voice_step", e.code)
                self.notify("error", str(e))
        except InputError as e:
            input_lost.set()
            if not self.cancel.is_set():
                with self._grants:
                    self.dialog_until = self.manual_until = 0
                self.notify("mic_issue", e.issue)
                if e.issue in (Issue.MISSING, Issue.UNAVAILABLE):
                    return True
        except Exception as e:
            if not self.cancel.is_set():
                self.notify("error", f"Микрофон • {e}")
                self.notify("voice_step", "ASR_FAIL")
        finally:
            if not buffered:
                self.notify("mic", "off")

    def check_input(self, stream, rate, block):
        maximum = 0
        for step in range(round(4 * rate / block)):
            if self.cancel.is_set():
                self.notify("input_check", "Проверка остановлена.")
                return
            data, overflow = read_input(stream, block)
            if overflow:
                continue
            x = mono(data)
            peak = float(np.max(np.abs(x)))
            maximum = max(peak, maximum)
            self.meter(spectrum(resample(x, rate)))
            if step % 3 == 0:
                # Convert -60..0 dBFS to a readable bar without persisting samples.
                self.notify(
                    "input_level",
                    level_percent(peak),
                )
        self.notify("voice_step", "SIGNAL" if maximum >= 0.003 else "SILENCE")
        self.notify(
            "input_check",
            "Микрофон доступен. Сигнал есть."
            if maximum >= 0.003
            else "Вход открылся, но сигнал очень слабый. Проверьте кнопку отключения, уровень и выбранный вход.",
        )

    def has_builtin(self, *, full=False):
        return self.builtin is not None and valid(
            self.builtin.parent, "Silero TTS", full=full
        )

    def speech_enabled(self):
        # Keep a user's explicit opt-out, even when the installer supplies Baya.
        return self.db.get("speak", self.has_builtin())

    def can_speak(self):
        return (
            self.db.get("speaker", "baya") == "Windows"
            or self.has_builtin()
            or valid(self.root, "Silero TTS")
        )

    def render(self, text):
        if self.synth is None:
            import torch

            p = (
                self.builtin
                if self.has_builtin()
                else self.root / CAT["Silero TTS"].file
            )
            if not p.is_file() or p.is_symlink():
                raise ValueError(
                    "Русский голос не найден. Восстановите AKI из полного комплекта или установите Silero TTS."
                )
            # Avoid the narrow fopen path on Windows. Verify and deserialize the
            # same open file, including when the profile contains Cyrillic.
            with p.open("rb") as source:
                if (
                    hashlib.file_digest(source, "sha256").hexdigest()
                    != CAT["Silero TTS"].sha
                ):
                    raise ValueError("Проверка Silero TTS не пройдена.")
                source.seek(0)
                torch.set_num_threads(2)
                self.synth = torch.package.PackageImporter(source).load_pickle(
                    "tts_models", "model"
                )
        speaker = self.db.get("speaker", "baya")
        return self.synth.apply_tts(
            text=spoken(text),
            speaker="baya" if speaker == "Windows" else speaker,
            sample_rate=24000,
        ).numpy()

    def speak(self, text, *, conversation=0):
        ticket, input_lost = self.begin_turn()

        @audio_session()
        def worker():
            with self.speech_lock:
                if ticket != self.epoch:
                    return
                self.playing.set()
                try:
                    self.notify("speech", "Синтез")
                    if self.db.get("speaker", "baya") == "Windows":
                        try:
                            if self.windows(text, ticket):
                                return
                        except Exception:
                            if not (
                                self.has_builtin() or valid(self.root, "Silero TTS")
                            ):
                                raise ValueError(
                                    "Русский голос Windows недоступен. Восстановите встроенный голос AKI."
                                ) from None
                    sd = output_driver()

                    echo = self.db.get("echo_filter", False)
                    output, output_rate = selected_device(self.db, sd, "output")
                    started = False
                    for phrase in re.findall(r".{1,180}(?:\s+|$)", text[:2000], re.S):
                        if ticket != self.epoch:
                            break
                        if not re.search("[а-яА-ЯёЁ0-9]", spoken(phrase)):
                            continue
                        x = self.render(phrase.strip())
                        x = (
                            resample(
                                x, 24000 * self.db.get("speed", 100) / 100, output_rate
                            )
                            * self.db.get("gain", 80)
                            / 100
                        )
                        if ticket != self.epoch:
                            return
                        options = dict(
                            device=output, samplerate=output_rate, dtype="float32"
                        )
                        try:
                            stream = sd.OutputStream(channels=1, **options)
                        except Exception:
                            stream = sd.OutputStream(channels=2, **options)
                            x = np.repeat(x[:, None], 2, axis=1)
                        with stream as out:
                            if ticket != self.epoch:
                                return
                            if not started:
                                self.notify("speech", "Ответ")
                                started = True
                            # PortAudio queues samples. Align the visible envelope
                            # with the DAC, without making the audio thread sleep.
                            latency = getattr(out, "latency", 0)
                            latency = (
                                min(0.35, latency)
                                if isinstance(latency, (float, int))
                                else 0
                            )
                            for i in range(0, len(x), 768):
                                if ticket != self.epoch:
                                    return
                                block = x[i : i + 768]
                                out.write(block)
                                due = time.monotonic() + max(
                                    0, latency - len(block) / output_rate
                                )
                                if echo and ticket == self.epoch:
                                    self.reference.write(
                                        block,
                                        output_rate,
                                        due,
                                        last=i + len(block) == len(x),
                                    )
                                bars = spectrum(
                                    block if block.ndim == 1 else block[:, 0]
                                )
                                if self.output_meter is None:
                                    self.meter(bars)
                                else:
                                    self.output_meter(ticket, due, bars)
                        time.sleep(self.db.get("pause", 150) / 1000)
                except Exception as e:
                    self.notify("error", f"Синтез • {e}")
                finally:
                    self.last_speech = time.monotonic()
                    if conversation:
                        self.invite(conversation, epoch=ticket, input_lost=input_lost)
                    self.playing.clear()
                    self.notify("speech", "Ожидание")

        threading.Thread(target=worker, daemon=False).start()

    def invite(self, seconds, *, epoch=None, input_lost=None):
        if type(seconds) is not int or not 3 <= seconds <= 30:
            return
        with self._grants:
            if (
                self.cancel.is_set()
                or self.input_lost.is_set()
                or (epoch is not None and epoch != self.epoch)
                or (input_lost is not None and input_lost is not self.input_lost)
            ):
                return
            self.dialog_start = time.monotonic()
            self.dialog_until = self.dialog_start + seconds
        self.notify("dialog_open", seconds)

    def windows(self, text, ticket):
        import pythoncom, win32com.client

        pythoncom.CoInitialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Volume = self.db.get("gain", 80)
            voice.Rate = int((self.db.get("speed", 100) - 100) / 10)
            for v in voice.GetVoices():
                languages = v.GetAttribute("Language").lower().split(";")
                if any(code.strip().lstrip("0") == "419" for code in languages):
                    voice.Voice = v
                    break
            else:
                return False
            voice.Speak(text[:2000], 1 | 16)
            self.notify("speech", "Ответ")
            while not voice.WaitUntilDone(50):
                if ticket != self.epoch:
                    voice.Speak("", 3)
                    break
            return True
        finally:
            pythoncom.CoUninitialize()

    @audio_session()
    def record(self, seconds):
        """Explicit, time-limited recording. Capture and recognition cannot run together."""
        import sounddevice as sd

        if self.db.get("hard_mute", False):
            raise ValueError(
                "Микрофон отключён. Используйте кнопку или горячую клавишу."
            )
        if not 1 <= seconds <= 300:
            raise ValueError("Запись от 1 до 300 секунд.")
        if self.capture and self.capture.is_alive():
            self.mute()
            self.capture.join(2)
            if self.capture.is_alive():
                raise ValueError("Завершите прослушивание.")
        self.cancel = threading.Event()
        self.capture = threading.current_thread()
        path = self.db.root / "Documents" / f"запись-{time.time_ns()}.wav"
        try:
            if self.db.get("hard_mute", False) or self.cancel.is_set():
                raise ValueError("Микрофон отключён.")
            device, rate = selected_device(self.db, sd, "input")
            with (
                input_stream(sd, device, rate) as stream,
                wave.open(str(path), "wb") as out,
            ):
                self.notify("mic", "record")
                out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                for i in range(seconds * 20):
                    if self.cancel.is_set():
                        break
                    data, _ = read_input(stream, rate // 20)
                    out.writeframesraw(data.astype("<i2").tobytes())
                    self.meter(spectrum(data[:, 0] / 32768))
            return "Запись сохранена • " + path.name
        except InputError as e:
            self.notify("mic_issue", e.issue)
            raise
        finally:
            self.capture = None
            self.notify("mic", "off")
