"""Run a synthetic Silero -> VAD -> Vosk routing probe. Never run a skill."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np

from aki.assistant import create
from aki.profile import Profile
from aki.storage import Store
from aki.voice import Voice, Recognizer, resample, vad

CASES = {
    "Аки, зайди в диспетчер задач": ["place_Taskmgr.exe"],
    "Аки, открой настройки микрофона": ["place_privacy-microphone"],
    "Аки, открой загрузки": ["place_374DE290-123F-4565-9164-39C4925E467B"],
    "Аки, открой дискорд": ["app"],
    "Аки, переключи звук на наушники": ["named_output"],
    "Аки, перенеси окно на другой монитор": ["desk_monitor"],
    "Аки, в хроме открой новую вкладку": ["browser_new_tab"],
    "Аки, короче, открой-ка мне, ммм, Яндекс, зайди на канал Димы Масленникова и включи последний выложенный ролик": [
        "app",
        "channel",
        "video_by_date",
    ],
    "Аки, открой канал, но не включай видео": ["channel"],
    "Аки, а теперь включи предыдущий": ["video_by_date"],
    "Аки, поставь на паузу": ["media"],
    "Аки, следующий трек": ["media"],
}


def check(root):
    with TemporaryDirectory() as directory:
        db = Store(Path(directory))
        voice = Voice(db, None, None, None)
        voice.root = root
        voice.builtin = root / "v4_ru.pt"
        engine = create(db)
        engine.ai = None
        rec = Recognizer(root)
        detector = vad(root)
        passed = 0
        for question, wanted in CASES.items():
            audio = np.pad(resample(voice.render(question), 24000), (3200, 24000))
            detector.reset()
            for pos in range(0, len(audio) - 511, 512):
                detector.accept_waveform(audio[pos : pos + 512])
            segments = []
            while not detector.empty():
                segments.append(np.array(detector.front.samples, dtype="f"))
                detector.pop()
            if len(segments) != 1:
                print("VAD", len(segments), question)
                continue
            result = rec.decode(segments[0])
            text = result.get("text", "")
            routes = []
            for part in engine.split_sequence(text, "voice"):
                skill, _ = engine.match(part)
                routes.append(skill.name if skill else "?")
            confident = Profile.confident(result)
            ok = confident and routes == wanted and text.startswith("аки ")
            passed += ok
            print(
                "OK" if ok else "REVIEW",
                text,
                routes,
                "confidence",
                confident,
                flush=True,
            )
        print(f"Routed with wake word and confidence threshold: {passed}/{len(CASES)}")
        db.close()
        return passed


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    check(parser.parse_args().models)
