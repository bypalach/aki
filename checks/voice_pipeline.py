"""Optional CPU integration check on Windows with local models and a temporary user.
No microphone or desktop actions. Optional HTTPS test stays on loopback.
"""

import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import numpy as np

from aki.assistant import create
from aki.profile import Profile
from aki.models import valid
from checks.wake_pipeline import ENROLLMENT
from aki.storage import Store
from aki.voice import Voice, resample, vad


def check_remote(engine, voice, profile, accepted, refused):
    import socket, requests
    from types import SimpleNamespace
    from aki.mobile import Mobile

    state = SimpleNamespace(
        engine=engine,
        db=engine.db,
        voice=voice,
        profile=profile,
        bus=Mock(),
        refresh=Mock(),
    )
    service = Mobile(state)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    code = service.start("127.0.0.1", port)
    try:
        with requests.Session() as client:
            client.trust_env = False
            client.verify = str(engine.db.root / "phone-cert.pem")
            token = client.post(service.url + "/pair", data=code, timeout=8).json()[
                "token"
            ]
            client.headers.update({"Authorization": "Bearer " + token})

            def send(x):
                pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
                return client.post(service.url + "/voice", data=pcm, timeout=20)

            r = send(accepted)
            assert r.status_code == 200 and r.json()["answer"] == "OK", (
                r.status_code,
                r.text,
            )
            assert send(refused).status_code == 400
            assert engine.desktop.site.call_count == 2
            print("PASS HTTPS /voice verified owner and rejected other voice")
    finally:
        service.stop()
        service.thread.join(5)


def check(models, phone=False):
    with TemporaryDirectory() as folder, closing(Store(folder)) as db:
        desktop = Mock()
        desktop.site.return_value = "OK"
        engine = create(db, desktop=desktop)
        profile = Profile(db)
        voice = Voice(db, lambda *_: None, lambda _: None, lambda *_: None)
        voice.root = voice.rec.root = models

        def say(text, person="aidar", *, legacy=False):
            db.set("speaker", person)
            samples = resample(voice.render(text), 24000)
            detector = vad(models)
            for i in range(0, len(samples), 512):
                detector.accept_waveform(samples[i : i + 512])
            detector.flush()
            assert not detector.empty()
            audio = np.asarray(detector.front.samples, dtype="f").copy()
            result = (
                voice.rec.decode(audio, legacy=True)
                if legacy
                else voice.recognize(audio, "enroll" if text in ENROLLMENT else "once")
            )
            print(person, result.get("text"), result.get("spk_frames"), flush=True)
            return audio, result

        upgrade = valid(models, "Диктор Vosk", full=True)
        if upgrade:
            for n, phrase in enumerate(ENROLLMENT, 1):
                assert profile.enroll(*say(phrase, legacy=True)) == n
            assert profile.legacy()
            owner_wave, _ = say("Аки, открой ютуб", legacy=True)
            assert len(voice.recognize(owner_wave)["spk"]) == 128
            previous = profile.path.read_bytes()
        for n, phrase in enumerate(ENROLLMENT, 1):
            assert profile.enroll(*say(phrase)) == n
            if upgrade and n < 3:
                assert profile.path.read_bytes() == previous
        assert not profile.legacy() and profile.load().size == 256
        assert not np.allclose(profile.load(), profile.load(noisy=True))
        print("PASS two distinct protected reference vectors")
        if upgrade:
            print(
                "PASS Vosk legacy DPAPI profile retained until third WeSpeaker enrollment"
            )
        assert profile.path.exists()
        assert not list(Path(folder).glob("*.wav"))
        profile = Profile(db)
        owner_wave, result = say("Аки, открой ютуб")
        report = profile.probe(owner_wave, result)
        assert "Голос подтверждён" in report and "Имя услышано" in report
        assert not desktop.mock_calls
        print("PASS non-executing check:", report, flush=True)
        accepted = profile.authorize(
            result, indicator=lambda s: print("owner score", s)
        )
        assert accepted == "открой ютуб"
        assert engine.run(accepted, "voice") == "OK"
        desktop.site.assert_called_once_with("https://www.youtube.com/")
        other_wave, other = say("Аки, открой ютуб", "baya")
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
        if phone:
            check_remote(engine, voice, profile, owner_wave, other_wave)
        profile.reset()
        assert not profile.path.exists()
        print("PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("--phone", action="store_true")
    args = parser.parse_args()
    check(args.models, args.phone)
