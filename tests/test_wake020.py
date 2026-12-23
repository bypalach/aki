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
