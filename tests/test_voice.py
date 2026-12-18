import numpy as np
from aki.voice import resample, spectrum, Voice
from aki.storage import Store


def test_audio():
    assert len(resample(np.zeros(48000), 48000)) == 16000
    assert max(spectrum(np.zeros(512))) == 0
    assert max(spectrum(np.sin(np.arange(512) * 0.4))) > 0


def test_absent(tmp_path):
    events = []
    v = Voice(Store(tmp_path), lambda *x: events.append(x), None, None)
    v.listen("once")
    assert events[-1] == ("mic", "off") and events[0][0] == "error"


from aki.profile import Profile, unit
import pytest


def test_verify(tmp_path):
    p = Profile(Store(tmp_path))
    v = np.eye(128)
    p.load = lambda: v[0]
    r = dict(text="аки время", spk=v[0], spk_frames=130, result=[{"conf": 0.95}])
    assert p.authorize(r) == "время"
    for patch in [
        dict(spk=v[1]),
        dict(result=[{"conf": 0.4}]),
        dict(spk_frames=20),
        dict(spk=None),
    ]:
        with pytest.raises(ValueError):
            p.authorize(r | patch)
    assert not p.authorize(r | dict(text="время"))
    assert not p.authorize(r, asleep=True)
    with pytest.raises(ValueError):
        p.enroll(np.zeros(80000), r)
    with pytest.raises(ValueError):
        unit(np.full(128, np.nan))


def test_disconnect_during_capture(tmp_path, monkeypatch):
    import sys
    from unittest.mock import MagicMock

    fake = MagicMock()
    fake.query_devices.return_value = {"default_samplerate": 48000}
    stream = fake.InputStream.return_value.__enter__.return_value
    stream.read.side_effect = OSError("audio device disconnected")
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr("aki.voice.vad", lambda _: MagicMock())
    events = []
    v = Voice(Store(tmp_path), lambda *x: events.append(x), None, None)
    v.listen("continuous")
    assert events[0] == ("mic", "continuous")
    assert events[1][0] == "error" and "disconnected" in events[1][1]
    assert events[-1] == ("mic", "off")


def test_interrupt_output(tmp_path, monkeypatch):
    import sys, threading
    from unittest.mock import MagicMock

    fake = MagicMock()
    fake.query_devices.return_value = {"default_samplerate": 48000}
    stream = fake.OutputStream.return_value.__enter__.return_value
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    ended = threading.Event()
    events = []

    def event(k, x):
        events.append((k, x))
        if x == "Ожидание":
            ended.set()

    v = Voice(Store(tmp_path), event, lambda bars: None, None)
    v.root.mkdir()
    (v.root / "v4_ru.pt").touch()
    v.render = lambda _: np.ones(240000, dtype="f")
    stream.write.side_effect = lambda _: v.stop()
    v.speak("Проверка прерывания.")
    assert ended.wait(3)
    assert stream.write.call_count == 1 and not v.playing.is_set()
    assert not any(k == "error" for k, _ in events)


def test_echo_blocked(tmp_path, monkeypatch):
    import sys
    from unittest.mock import MagicMock

    fake = MagicMock()
    fake.query_devices.return_value = {"default_samplerate": 16000}
    stream = fake.InputStream.return_value.__enter__.return_value
    stream.read.side_effect = [(np.zeros((512, 1)), False)] * 2 + [OSError("stop")]
    detector = MagicMock()
    detector.empty.return_value = False
    detector.front.samples = np.zeros(5000)
    monkeypatch.setattr("aki.voice.vad", lambda _: detector)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    seen = []
    v = Voice(
        Store(tmp_path),
        lambda *_: None,
        lambda _: None,
        lambda *args: seen.append(args),
    )
    v.playing.set()
    v.rec.decode = lambda _: {"text": "аки открой браузер"}
    v.listen("continuous")
    assert not seen


def test_changed_device_does_not_capture(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import sys

    db = Store(tmp_path)
    db.set("input", 2)
    db.set("input_name", "Микрофон гарнитуры")
    sd = Mock()
    sd.query_devices.return_value = {
        "name": "Постороннее устройство",
        "default_samplerate": 16000,
    }
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr("aki.voice.vad", lambda *_: Mock())
    events = []
    v = Voice(db, lambda *x: events.append(x), None, None)
    v.listen("continuous")
    assert not sd.InputStream.called
    assert "Устройство изменилось" in events[0][1]


def test_hard_mute_blocks_record(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import sys

    db = Store(tmp_path)
    db.set("hard_mute", True)
    sd = Mock()
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    v = Voice(db, lambda *_: None, None, None)
    with pytest.raises(ValueError, match="отключён"):
        v.record(5)
    assert not sd.InputStream.called and not list(tmp_path.rglob("*.wav"))
