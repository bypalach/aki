import numpy as np
from aki.voice import resample, spectrum, Voice
from aki.audio_status import Issue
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
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr("aki.voice.vad", lambda _: MagicMock())
    events = []
    v = Voice(Store(tmp_path), lambda *x: events.append(x), None, None)
    v.listen("continuous")
    assert events[0] == ("mic", "continuous")
    assert events[1] == ("mic_issue", Issue.MISSING)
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
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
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
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    monkeypatch.setattr("aki.voice.vad", lambda *_: Mock())
    events = []
    v = Voice(db, lambda *x: events.append(x), None, None)
    v.listen("continuous")
    assert not sd.InputStream.called
    assert events[0] == ("mic_issue", Issue.CHANGED)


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


def test_probe_checks_owner_even_when_verification_disabled(tmp_path):
    db = Store(tmp_path)
    db.set("verify", False)
    p = Profile(db)
    v = np.eye(128, dtype="f")
    p.load = lambda: v[0]
    sample = np.full(60000, 0.1, dtype="f")
    r = dict(
        text="аки выключи компьютер", spk=v[0], spk_frames=370, result=[dict(conf=0.98)]
    )
    scores = []
    text = p.probe(sample, r, scores.append)
    assert scores == [100] and "Голос подтверждён" in text and "Имя услышано" in text
    assert "выключи" not in text
    rejected = p.probe(sample, r | dict(spk=v[1]), scores.append)
    assert scores == [100, 0] and "не подтверждён" in rejected
    absent = p.probe(
        sample, r | dict(text="экран", spk_frames=10, result=[dict(conf=0.2)])
    )
    assert "длинную" in absent and "не распознано" in absent and "неуверенно" in absent
    assert "перегружен" in p.probe(np.ones_like(sample), r)
    assert "Слабый" in p.probe(np.zeros_like(sample), r)
    assert "Не удалось" in p.probe(np.asarray([np.nan]), r)
    assert not db.rows("event") and not db.rows("memory") and not db.rows("alarm")
    db.close()


def test_spoken_confidence_fails_closed(tmp_path):
    p = Profile(Store(tmp_path))
    p.db.set("verify", False)
    for words in ([], [{}], [{"conf": 0.47}, {"conf": 1.0}], [{"conf": 0.76}]):
        with pytest.raises(ValueError, match="Не уверен"):
            p.authorize(dict(text="аки время", result=words))
    p.db.close()


def test_profile_retry_retains_two_samples_and_prior_profile(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from pathlib import Path

    db = Store(tmp_path)
    profile = Profile(db)
    profile.path.write_bytes(b"old")
    pcm = np.full(68000, 0.11, dtype="f")
    r = dict(spk=np.ones(128), spk_frames=340)
    fake = SimpleNamespace(CryptProtectData=lambda *a: b"protected")
    monkeypatch.setitem(sys.modules, "win32crypt", fake)
    assert profile.enroll(pcm, r) == 1
    assert profile.enroll(pcm, r) == 2

    def fail(*a):
        raise PermissionError()

    with monkeypatch.context() as m:
        m.setattr(Path, "replace", fail)
        with pytest.raises(PermissionError):
            profile.enroll(pcm, r)
    assert profile.path.read_bytes() == b"old" and len(profile.samples) == 2
    assert not list(tmp_path.glob("*.tmp"))
    assert profile.enroll(pcm, r) == 3 and not profile.samples
    assert profile.path.read_bytes() == b"protected"
    db.close()


def test_enrollment_upgrades_only_after_three_verified_samples(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    db = Store(tmp_path)
    v = Voice(db, None, None, None)
    p = v.profile
    fake = SimpleNamespace(
        CryptProtectData=lambda b, *_: b"owned:" + b,
        CryptUnprotectData=lambda b, *_: ("AKI", b.removeprefix(b"owned:")),
    )
    monkeypatch.setitem(sys.modules, "win32crypt", fake)
    pcm = np.full(69000, 0.09, dtype="f")
    old = dict(spk=np.ones(128), spk_frames=345)
    new = dict(spk=np.ones(256), spk_frames=345)
    for n in range(1, 4):
        assert p.enroll(pcm, old) == n
    assert Profile(db).legacy()
    previous = p.path.read_bytes()
    v.rec.decode = lambda x, **kw: old if kw.get("legacy") else new
    assert v.recognize(pcm) is old
    for n in (1, 2):
        assert p.enroll(pcm, v.recognize(pcm, "enroll")) == n
        assert p.path.read_bytes() == previous and v.recognize(pcm, "probe") is old
    with pytest.raises(ValueError, match="модель"):
        p.enroll(pcm, old)
    assert p.enroll(pcm, new) == 3
    assert p.load().size == 256 and not p.legacy() and v.recognize(pcm) is new
    with pytest.raises(ValueError, match="изменился"):
        p.verify_speaker(old, lambda *_: None)
    assert not list(tmp_path.rglob("*.wav"))
    db.close()


def test_speaker_threshold_and_dimension(tmp_path):
    db = Store(tmp_path)
    p = Profile(db)
    vectors = np.eye(256, dtype="f")
    p.load = lambda: vectors[0]
    result = dict(spk_frames=150, spk=0.6 * vectors[0] + 0.8 * vectors[1])
    scores = []
    with pytest.raises(ValueError, match="подтверждён"):
        p.verify_speaker(result, scores.append)
    assert scores == [60]
    db.set("threshold", 55)
    p.verify_speaker(result, scores.append)
    for invalid in (
        np.ones(512),
        np.ones((128, 1)),
        np.full(256, np.nan),
        np.zeros(128),
    ):
        with pytest.raises(ValueError):
            unit(invalid)
    db.close()


def test_we_speaker_checks_file_before_native_code(tmp_path, monkeypatch):
    import sys
    from unittest.mock import Mock
    from aki.voice import Recognizer
    from aki.models import CAT

    rec = Recognizer(tmp_path)
    so = Mock()
    monkeypatch.setitem(sys.modules, "sherpa_onnx", so)
    pcm = np.zeros(65000, dtype="f")
    data = {"result": [dict(start=0.3, end=0.6)]}
    rec.embed(pcm, data)
    assert not so.mock_calls and "spk" not in data
    data["result"][0]["end"] = 2.3
    model = CAT["Диктор"]
    # Use a wrong digest despite the exact expected size.
    with (tmp_path / model.file).open("wb") as f:
        f.truncate(model.size)
    with pytest.raises(ValueError, match="Диктор"):
        rec.embed(pcm, data)
    assert not so.mock_calls and rec.extractor is None
    calls = []
    monkeypatch.setattr(
        "aki.voice.valid", lambda root, key, full: calls.append((key, full)) or True
    )
    extractor = so.SpeakerEmbeddingExtractor.return_value
    extractor.dim = 128
    with pytest.raises(ValueError, match="размерность"):
        rec.embed(pcm, data)
    assert rec.extractor is None
    extractor.dim = 256
    extractor.compute.return_value = np.ones(256)
    rec.embed(pcm, data)
    rec.embed(pcm, data)
    assert calls == [("Диктор", True), ("Диктор", True)]
    assert data["spk_frames"] == 200 and len(data["spk"]) == 256
    assert extractor.create_stream.call_count == 2


def test_probe_background_noise_is_diagnostic_only(tmp_path):
    from aki.profile import broadband_noise

    rng = np.random.default_rng(227)
    signal = (0.15 * np.sin(2 * np.pi * 310 * np.arange(32000) / 16000)).astype("f")
    profile = Profile(Store(tmp_path))
    clean = signal.copy()
    clean[:1000] = rng.normal(0.0, 0.05, 1000)
    assert not broadband_noise(clean)
    assert not broadband_noise(np.zeros(100))
    noisy = signal + rng.normal(0, 0.02, len(signal))
    assert broadband_noise(noisy)
    profile.load = lambda: unit(np.ones(256))
    r = dict(
        text="аки время", spk=np.ones(256), spk_frames=180, result=[dict(conf=0.99)]
    )
    assert "постоянный шум" in profile.probe(noisy, r)
    assert "постоянный шум" not in profile.probe(clean, r)
    assert profile.authorize(r) == "время"
    with pytest.raises(ValueError):
        profile.enroll(np.full(70000, np.nan), r)
    assert not profile.samples
    profile.db.close()


def test_dual_profile_selects_exactly_one_reference(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    from aki.profile import DUAL_HEADER

    fake = SimpleNamespace(
        CryptProtectData=lambda b, *_: b"key" + b,
        CryptUnprotectData=lambda b, *_: ("AKI", b[3:]),
    )
    monkeypatch.setitem(sys.modules, "win32crypt", fake)
    p = Profile(Store(tmp_path))
    a, b = np.eye(256, dtype="f")[:2]
    x = np.full(70000, 0.08, dtype="f")
    r = dict(spk=a, spk_noise=b, spk_frames=250)
    assert p.enroll(x, r) == 1
    with pytest.raises(ValueError, match="отличается"):
        p.enroll(x, r | dict(spk=0.6 * a + 0.8 * b))
    assert len(p.samples) == 1 and not p.path.exists()
    assert p.enroll(x, r) == 2 and p.enroll(x, r) == 3
    data = p.path.read_bytes()
    assert data.startswith(b"key" + DUAL_HEADER)
    np.testing.assert_allclose(p.load(), a)
    np.testing.assert_allclose(p.load(noisy=True), unit(a + b), atol=1e-6)
    p.db.set("threshold", 80)
    levels = []
    p.verify_speaker(r, levels.append)
    with pytest.raises(ValueError, match="подтверждён"):
        p.verify_speaker(r | dict(broadband=True), levels.append)
    assert levels == [100, 70]
    p.verify_speaker(r | dict(broadband=True, spk=a + b), levels.append)
    with pytest.raises(ValueError, match="подтверждён"):
        p.verify_speaker(r | dict(spk=a + b), levels.append)
    assert levels == [100, 70, 100, 70]
    assert p.enroll(x, r) == 1
    p.discard_samples()
    assert not p.samples and p.path.read_bytes() == data
    for bad in (data[:-1], data + b"!", b"x" * 18000):
        p.path.write_bytes(bad)
        with pytest.raises(ValueError, match="профиль"):
            p.load()
    p.reset()
    assert not p.path.exists()
    p.db.close()


def test_no_round_up_at_speaker_threshold(tmp_path):
    from aki.profile import DEFAULT_THRESHOLD

    p = Profile(Store(tmp_path))
    a, b = np.eye(256, dtype="f")[:2]
    p.load = lambda: a
    score = DEFAULT_THRESHOLD / 100 - 0.001
    candidate = score * a + (1 - score**2) ** 0.5 * b
    levels = []
    with pytest.raises(ValueError, match="подтверждён"):
        p.verify_speaker(dict(spk=candidate, spk_frames=450), levels.append)
    assert levels == [DEFAULT_THRESHOLD - 1]
    for invalid in (0, 1, 99, True, None, 50.5):
        p.db.set("threshold", invalid)
        with pytest.raises(ValueError, match="порог"):
            p.verify_speaker(dict(spk=a, spk_frames=450), levels.append)
    p.db.close()


@pytest.mark.parametrize("mode", ["draft", "probe", "wake_test", "enroll", "continuous"])
def test_playback_starting_during_recognition_keeps_non_command_modes(
    tmp_path, monkeypatch, mode
):
    """A notification may start speaking after VAD, during slow recognition."""
    import sys
    from unittest.mock import MagicMock, Mock

    device = MagicMock()
    device.query_devices.return_value = {"default_samplerate": 16000}
    stream = device.InputStream.return_value.__enter__.return_value
    stream.read.side_effect = [(np.zeros((512, 1)), False), OSError("end")]
    detector = MagicMock()
    detector.empty.return_value = False
    detector.front.samples = np.ones(16000, dtype="f")
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.audio_status.denied", lambda: False)
    monkeypatch.setitem(sys.modules, "sounddevice", device)
    monkeypatch.setattr("aki.voice.vad", lambda _: detector)
    heard = Mock()
    voice = Voice(Store(tmp_path), Mock(), Mock(), heard)

    def recognize(audio, source):
        assert source == mode
        voice.playing.set()
        return {"text": "аки замолчи"}

    voice.recognize = recognize
    voice.listen(mode)
    heard.assert_called_once()
    assert heard.call_args.args[0] == ("interrupt" if mode == "continuous" else mode)


@pytest.mark.parametrize("mode", ["once", "continuous", "probe", "wake_test"])
def test_pause_per_voice_mode_preserves_enrollment(tmp_path, monkeypatch, mode):
    from unittest.mock import Mock
    from aki.voice import DEFAULT_PAUSE_MS

    db = Store(tmp_path)
    v = Voice(db, None, None, None)
    detector = Mock()
    monkeypatch.setattr("aki.voice.vad", detector)
    assert DEFAULT_PAUSE_MS == 650
    v.speech_detector(mode)
    detector.assert_called_once_with(v.root)
    db.set("command_pause_ms", 1100)
    v.speech_detector(mode)
    detector.assert_called_with(v.root, 1100)
    v.speech_detector("enroll")
    detector.assert_called_with(v.root)
    detector.reset_mock()
    assert v.speech_detector("level") is None
    detector.assert_not_called()
    db.set("command_pause_ms", 40000)
    v.speech_detector(mode)
    detector.assert_called_once_with(v.root)
    db.close()
