import numpy as np
import pytest
from aki.speech.lab import save_wav, read_wav, metrics, mono, describe


def test_lab(tmp_path):
    p = tmp_path / "фраза.wav"
    x = np.sin(np.arange(16000) * 0.12)
    save_wav(p, x)
    with pytest.raises(FileExistsError):
        save_wav(p, x)
    y, rate = read_wav(p)
    assert np.allclose(y, x, atol=0.00005)
    assert "16000" in describe(y, rate)
    p.write_bytes(p.read_bytes()[:-12])
    with pytest.raises(ValueError):
        read_wav(p)


def test_levels():
    x = np.array([[-32768, 0], [32767, 0]], dtype="<i2")
    assert mono(x)[0] == -1
    assert mono(np.array([[2.0, 2.0]]))[0] == 1
    assert mono(np.array([[1.0, -1.0]]))[0] == 1
    with pytest.raises(ValueError):
        mono([float("nan")])
    m = metrics([("два слова", "два", 10), ("три", "три", 30)])
    assert m["wer"] == 1 / 3 and m["p50"] == 20
