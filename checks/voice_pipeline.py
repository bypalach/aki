"""Optional CPU integration check on Windows with local models and a temporary user.
No microphone, network or system actions are used.
"""

import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import numpy as np

from aki.assistant import create
from aki.profile import Profile
from aki.storage import Store
from aki.voice import Voice, resample, vad


def check(models):
    with TemporaryDirectory() as folder, closing(Store(folder)) as db:
        desktop = Mock()
        desktop.site.return_value = "OK"
        engine = create(db, desktop=desktop)
        profile = Profile(db)
        voice = Voice(db, lambda *_: None, lambda _: None, lambda *_: None)
        voice.root = voice.rec.root = models

        def say(text, person="aidar"):
            db.set("speaker", person)
            samples = resample(voice.render(text), 24000)
            detector = vad(models)
            for i in range(0, len(samples), 512):
                detector.accept_waveform(samples[i : i + 512])
            detector.flush()
            assert not detector.empty()
            audio = np.asarray(detector.front.samples, dtype="f").copy()
            result = voice.rec.decode(audio)
            print(person, result.get("text"), result.get("spk_frames"), flush=True)
            return audio, result

        for n, phrase in enumerate(
            [
                "Подскажи пожалуйста, сколько сейчас времени и какая сегодня погода.",
                "Сегодня я настраиваю персональный голосовой помощник на своём компьютере.",
                "Расскажи мне пожалуйста, какие задачи мне нужно выполнить сегодня утром.",
            ],
            1,
        ):
            assert profile.enroll(*say(phrase)) == n
        assert profile.path.exists()
        assert not list(Path(folder).glob("*.wav"))
        profile = Profile(db)
        _, result = say("Аки, открой ютуб")
        accepted = profile.authorize(
            result, indicator=lambda s: print("owner score", s)
        )
        assert accepted == "открой ютуб"
        assert engine.run(accepted, "voice") == "OK"
        desktop.site.assert_called_once_with("https://www.youtube.com/")
        _, other = say("Аки, открой ютуб", "baya")
        try:
            profile.authorize(
                other, manual=True, indicator=lambda s: print("other score", s)
            )
        except ValueError as exc:
            assert "Голос не подтверждён" in str(exc)
        else:
            raise AssertionError(
                "Unexpected acceptance of a different synthetic speaker"
            )
        profile.reset()
        assert not profile.path.exists()
        print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", type=Path)
    check(parser.parse_args().models)
