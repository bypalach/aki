"""Offline audio processing. No audio files are created during recognition."""

import json, threading, time, re, wave
import numpy as np
from .models import CAT, digest
from .russian import spoken


def devices():
    import sounddevice as sd

    return [
        (i, d["name"], d["max_input_channels"], d["max_output_channels"])
        for i, d in enumerate(sd.query_devices())
    ]


def resample(x, rate, target=16000):
    return np.interp(np.arange(0, len(x), rate / target), np.arange(len(x)), x).astype(
        "f"
    )


def spectrum(x):
    bins = np.abs(np.fft.rfft(x * np.hanning(len(x)), n=512))[:192]
    return np.clip(np.sqrt(bins.reshape(32, 6).mean(axis=1) / 3), 0, 1).tolist()


def vad(root):
    import sherpa_onnx as so

    p = root / "vad.onnx"
    if not p.is_file():
        raise ValueError("Установите Silero VAD в разделе моделей.")
    c = so.VadModelConfig()
    c.silero_vad.model = str(p)
    c.silero_vad.min_silence_duration = 0.65
    c.silero_vad.max_speech_duration = 14
    c.sample_rate = 16000
    return so.VoiceActivityDetector(c, buffer_size_in_seconds=25)


class Recognizer:
    def __init__(self, root):
        self.root = root
        self.guard = threading.Lock()
        self.model = None

    def decode(self, x, *, check_name=True):
        import vosk

        with self.guard:
            if self.model is None:
                paths = [self.root / CAT[k].file for k in ("Речь RU", "Диктор")]
                if not all(p.is_dir() for p in paths):
                    raise ValueError("Скачайте модели речи и диктора.")
                vosk.SetLogLevel(-1)
                self.spk = vosk.SpkModel(str(paths[1]))
                self.model = vosk.Model(str(paths[0]))
            r = vosk.KaldiRecognizer(self.model, 16000, self.spk)
            r.SetWords(True)
            pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
            r.AcceptWaveform(pcm)
            result = json.loads(r.FinalResult())
            words = result.get("result", [])
            if check_name and words and words[0]["word"] in ("окей", "оки", "аки"):
                # Compete with "окей" and unknown speech; never force a name-only grammar.
                offset = max(0, round((words[0]["start"] - 0.09) * 16000))
                grammar = json.dumps(
                    ["аки", "эй аки", "слушай аки", "окей", "[unk]"], ensure_ascii=False
                )
                wake = vosk.KaldiRecognizer(self.model, 16000, grammar)
                wake.SetWords(True)
                wake.AcceptWaveform(pcm[2 * offset : 2 * (offset + 14000)])
                candidates = json.loads(wake.FinalResult()).get("result", [])
                for word in candidates:
                    if word["start"] > 0.22:
                        break
                    if word["word"] == "[unk]":
                        continue
                    if word["word"] == "аки" and word["conf"] >= 0.75:
                        words[0].update(word="аки", conf=word["conf"])
                        result["text"] = " ".join(z["word"] for z in words)
                    break
            return result

    def transcribe(self, path):
        with wave.open(str(path), "rb") as f:
            if f.getsampwidth() != 2 or f.getnchannels() not in (1, 2):
                raise ValueError("Нужен WAV PCM16.")
            rate = f.getframerate()
            if not 8000 <= rate <= 96000:
                raise ValueError("Частота должна быть от 8 до 96 кГц.")
            parts = []
            while data := f.readframes(rate * 20):
                x = (
                    np.frombuffer(data, "<i2")
                    .reshape(-1, f.getnchannels())
                    .mean(axis=1)
                    / 32768
                )
                parts.append(
                    self.decode(resample(x, rate), check_name=False).get("text", "")
                )
            return " ".join(parts)


class Voice:
    def __init__(self, db, notify, meter, heard):
        self.db, self.notify, self.meter, self.heard = db, notify, meter, heard
        self.root = db.root / "models"
        self.rec = Recognizer(self.root)
        self.cancel = threading.Event()
        self.capture = None
        self.playing = threading.Event()
        self.speech_lock = threading.Lock()
        self.epoch = 0
        self.synth = None
        self.last_speech = 0
        self.manual_until = 0

    def stop(self):
        self.epoch += 1

    def mute(self):
        self.manual_until = 0
        self.cancel.set()

    def start(self, mode="once"):
        if self.capture and self.capture.is_alive():
            raise ValueError("Сначала остановите микрофон.")
        self.stop()
        self.cancel = threading.Event()
        self.capture = threading.Thread(target=self.listen, args=(mode,), daemon=True)
        self.capture.start()

    def listen(self, mode):
        try:
            import sounddevice as sd

            detector = vad(self.root)
            device = self.db.get("input")
            rate = int(sd.query_devices(device, "input")["default_samplerate"])
            block = round(rate * 512 / 16000)
            with sd.InputStream(
                device=device,
                samplerate=rate,
                channels=1,
                dtype="float32",
                blocksize=block,
            ) as stream:
                self.notify("mic", mode)
                until = time.monotonic() + 18
                overlap = False
                while not self.cancel.is_set():
                    if mode != "continuous" and time.monotonic() > until:
                        raise ValueError("Не услышал речь.")
                    x, overflow = stream.read(block)
                    speaking = (
                        self.playing.is_set()
                        or time.monotonic() - self.last_speech < 0.4
                    )
                    if overflow or speaking != overlap:
                        detector.reset()
                        overlap = speaking
                        continue
                    if speaking and mode != "continuous":
                        continue
                    x = resample(x[:, 0], rate)[:512]
                    self.meter(spectrum(x))
                    detector.accept_waveform(x)
                    if not detector.empty():
                        audio = np.asarray(detector.front.samples, dtype="f").copy()
                        detector.pop()
                        if self.cancel.is_set():
                            break
                        result = self.rec.decode(audio)
                        if overlap or self.playing.is_set():
                            if result.get("text") in (
                                "аки замолчи",
                                "замолчи",
                                "эй аки замолчи",
                                "слушай аки замолчи",
                            ):
                                self.heard("interrupt", audio, result)
                        elif not self.cancel.is_set():
                            once = (
                                mode == "continuous"
                                and time.monotonic() < self.manual_until
                            )
                            self.manual_until = 0
                            self.heard("once" if once else mode, audio, result)
                        if mode != "continuous":
                            break
        except Exception as e:
            self.notify("error", f"Микрофон • {e}")
        finally:
            self.notify("mic", "off")

    def render(self, text):
        import torch

        p = self.root / "v4_ru.pt"
        if self.synth is None:
            if digest(p) != CAT["Silero TTS"].sha:
                raise ValueError("Проверка Silero TTS не пройдена.")
            torch.set_num_threads(2)
            self.synth = torch.package.PackageImporter(str(p)).load_pickle(
                "tts_models", "model"
            )
        return self.synth.apply_tts(
            text=spoken(text), speaker=self.db.get("speaker", "baya"), sample_rate=24000
        ).numpy()

    def speak(self, text):
        self.stop()
        ticket = self.epoch

        def worker():
            with self.speech_lock:
                if ticket != self.epoch:
                    return
                self.playing.set()
                self.notify("speech", "Ответ")
                try:
                    if self.db.get("speaker", "baya") == "Windows":
                        self.windows(text, ticket)
                        return
                    import sounddevice as sd

                    if not (self.root / "v4_ru.pt").is_file():
                        raise ValueError("Скачайте Silero TTS или выберите Windows.")
                    output = self.db.get("output")
                    output_rate = int(
                        sd.query_devices(output, "output")["default_samplerate"]
                    )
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
                        with sd.OutputStream(
                            device=output,
                            samplerate=output_rate,
                            channels=1,
                            dtype="float32",
                        ) as out:
                            for i in range(0, len(x), 768):
                                if ticket != self.epoch:
                                    return
                                self.meter(spectrum(x[i : i + 768]))
                                out.write(x[i : i + 768])
                        time.sleep(self.db.get("pause", 150) / 1000)
                except Exception as e:
                    self.notify("error", f"Синтез • {e}")
                finally:
                    self.last_speech = time.monotonic()
                    self.playing.clear()
                    self.notify("speech", "Ожидание")

        threading.Thread(target=worker, daemon=True).start()

    def windows(self, text, ticket):
        import pythoncom, win32com.client

        pythoncom.CoInitialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Volume = self.db.get("gain", 80)
            voice.Rate = int((self.db.get("speed", 100) - 100) / 10)
            for v in voice.GetVoices():
                if "419" in v.GetAttribute("Language"):
                    voice.Voice = v
                    break
            voice.Speak(text[:2000], 1 | 16)
            while not voice.WaitUntilDone(50):
                if ticket != self.epoch:
                    voice.Speak("", 3)
                    break
        finally:
            pythoncom.CoUninitialize()

    def record(self, seconds):
        """Explicit, time-limited recording. Capture and recognition cannot run together."""
        import sounddevice as sd

        if not 1 <= seconds <= 300:
            raise ValueError("Запись от 1 до 300 секунд.")
        if self.capture and self.capture.is_alive():
            self.mute()
            self.capture.join(2)
            if self.capture.is_alive():
                raise ValueError("Завершите прослушивание.")
        self.cancel = threading.Event()
        self.capture = threading.current_thread()
        device = self.db.get("input")
        path = self.db.root / "Documents" / f"запись-{time.time_ns()}.wav"
        try:
            rate = int(sd.query_devices(device, "input")["default_samplerate"])
            with (
                sd.InputStream(
                    device=device, samplerate=rate, channels=1, dtype="int16"
                ) as stream,
                wave.open(str(path), "wb") as out,
            ):
                self.notify("mic", "record")
                out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                for i in range(seconds * 20):
                    if self.cancel.is_set():
                        break
                    data, _ = stream.read(rate // 20)
                    out.writeframesraw(data.astype("<i2").tobytes())
                    self.meter(spectrum(data[:, 0] / 32768))
            return "Запись сохранена • " + path.name
        finally:
            self.capture = None
            self.notify("mic", "off")
