import sys
from types import SimpleNamespace

import numpy as np
import pytest

from aki.speech import wake
from aki.storage import Store


def voice(i=0):
    """Synthetic two-vowel envelope, no human recordings."""
    t = np.arange(2048 + 24 * i) / 16000
    first = np.sin(2 * np.pi * (350 + i) * t) * np.hanning(len(t))
    second = np.sin(2 * np.pi * (800 + i) * t) * np.hanning(len(t))
    return (
        np.r_[np.zeros(512), first, np.zeros(1024), second, np.zeros(2048)].astype("f")
        * 0.3
    )


def hits(detector, x):
    x = np.pad(x, (0, -len(x) % 512))
    return [v for block in x.reshape(-1, 512) if (v := detector.feed(block))]


@pytest.fixture
def db(tmp_path, monkeypatch):
    def protect(data, *args):
        return data[::-1]

    monkeypatch.setitem(
        sys.modules,
        "win32crypt",
        SimpleNamespace(
            CryptProtectData=protect,
            CryptUnprotectData=lambda b, *args: ("AKI wake", b[::-1]),
        ),
    )
    db = Store(tmp_path)
    yield db
    db.close()


def test_streaming(db):
    assert not wake.Detector(db).enabled
    threshold = wake.calibrate(db, [voice(i) for i in range(10)])
    d = wake.Detector(db)
    assert d.enabled and d.threshold == threshold
    assert len(hits(d, np.tile(voice(3) * 0.04, 2))) == 1
    assert len(hits(d, np.r_[np.zeros(24000), voice(4)])) == 1
    d.reset()
    assert hits(d, voice(6))
    d.reset()
    assert not hits(d, np.zeros(16000))
    assert not hits(d, np.random.default_rng(20).normal(0, 0.05, 16000 * 2))
    assert not hits(d, np.sin(np.arange(16000) * 0.4))
    assert d.features.shape == (wake.HISTORY, wake.BANDS)
    d.reset()
    assert not d.features.any()
    wake.clear(db)
    assert not wake.Detector(db).enabled


def test_safety_and_settings(db):
    wake.calibrate(db, [voice(i) for i in range(10)])
    db.set("wake_sensitivity", 90)
    d = wake.Detector(db)
    db.set("wake_sensitivity", 10)
    assert d.threshold < wake.Detector(db).threshold
    with pytest.raises(ValueError):
        wake.calibrate(db, [voice(1)] * 9)
    for bad in (np.zeros(8192), np.ones(8192), np.full(8192, np.nan)):
        with pytest.raises(ValueError):
            wake.calibrate(db, [voice(1)] * 9 + [bad])
        assert wake.Detector(db).enabled
    assert not d.feed(np.full(512, np.nan))
    assert not d.feed(np.zeros(33))
    db.set(wake.KEY, "corrupt!")
    d = wake.Detector(db)
    assert d.error and not d.enabled and not d.feed(voice(1))


def test_veto():
    for text in [
        "Маки",
        "Раки",
        "Таки",
        "Баки",
        "Знаки",
        "Собаки",
        "Хаки",
        "Какие",
        "Подарки",
        "Активация",
        "Окей",
    ]:
        assert wake.confusable("Эй, " + text + ", открой окно")
    assert not wake.confusable("Аки, какие подарки?")


def test_acceptance_partitions_and_does_not_learn_from_control(monkeypatch):
    from checks import wake_acceptance020 as acceptance

    # At sensitivity 50 (threshold .83) a similar word reaches .84.
    # A second positive just above .85 must not be lost on the tuning set.
    names = [voice(i) for i in range(10)]
    lengths, templates, _ = wake._prepare(names)
    monkeypatch.setattr(acceptance, "_prepare", lambda _: (lengths, templates, 0.83))
    monkeypatch.setattr(acceptance, "wake_score", lambda detector, x: x[0])
    tune = [(True, np.array([0.8541])), (False, np.array([0.84]))]
    test = [(True, np.array([0.835])), (False, np.array([0.11]))]
    result = acceptance.evaluate(names, tune, test)
    assert result["sensitivity"] == 40
    assert result["test_default"]["hits"] == 1
    assert result["test_selected"]["frr"] == 1
    with pytest.raises(ValueError, match="дважды"):
        acceptance.evaluate(names, tune, tune)
    with pytest.raises(ValueError, match="отрицательные"):
        acceptance.evaluate(names, tune[:1], test)


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_acceptance_background_streams_pcm(rate, tmp_path):
    import wave

    from checks.wake_acceptance020 import background

    path = tmp_path / "проверка.wav"
    samples = rate * 2 + 161
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, rate, 0, "NONE", ""))
        out.writeframes(bytes(samples * 4))
    frames = []

    def feed(frame):
        assert frame.shape == (512,) and not frame.any()
        frames.append(1)
        return len(frames) == 1

    d = SimpleNamespace(reset=frames.clear, feed=feed)
    result = background(d, [path])
    assert len(frames) == int(np.ceil(samples / rate * 16000 / 512))
    assert result["candidates"] == 1
    assert result["per_hour"] == pytest.approx(3600 * rate / samples)
    path.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(ValueError, match="Неполный"):
        background(d, [path])


def test_acceptance_local_wav_cli(tmp_path, capsys, monkeypatch):
    import json

    from aki.speech.lab import save_wav
    from checks.wake_acceptance020 import main

    root = tmp_path / "личная выборка"
    for i in range(10):
        folder = root / "enroll"
        folder.mkdir(parents=True, exist_ok=True)
        save_wav(folder / f"{i}.wav", voice(i))
    for index, stage in enumerate(("tune", "test")):
        for kind in ("positive", "negative"):
            folder = root / stage / kind
            folder.mkdir(parents=True)
            x = voice(10 + index) if kind == "positive" else np.zeros(16000 + index)
            save_wav(folder / "секрет.wav", x)
    before = set(root.rglob("*"))
    monkeypatch.setattr(sys, "argv", ["accept", str(root)])
    main()
    printed = capsys.readouterr().out
    assert "секрет" not in printed and str(root) not in printed
    control = json.loads(printed)["test_selected"]
    assert control["recall"] == 1 and control["far"] == 0
    assert before == set(root.rglob("*"))
