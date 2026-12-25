from unittest.mock import Mock

import numpy as np
import pytest

from aki.speech.recognition import backup, select
from aki.storage import Store
from aki.voice import Voice


@pytest.fixture
def v(tmp_path):
    db = Store(tmp_path)
    db.set("verify", False)
    db.set("stt_primary", "vosk")
    db.set("stt_backup", "small")
    v = Voice(db, Mock(), Mock(), Mock())
    v.pool.available = lambda: ["vosk", "giga", "small"]
    v.vosk_read = Mock(side_effect=MemoryError)
    v.pool.transcribe = Mock(return_value="открой блокнот")
    yield v
    db.close()


AUDIO = np.sin(np.arange(32000) * 0.17).astype("f") * 0.1
AUDIO[:9000] = 0


def test_explicit_fallback_reuses_samples(v):
    result = v.recognize(AUDIO)
    assert result["backend"] == "small" and result["signal_ok"]
    v.pool.transcribe.assert_called_once_with("small", AUDIO)
    v.notify.assert_called_once_with("voice_step", "STT_FALLBACK")


def test_giga_without_vosk(v):
    v.pool.available = lambda: ["giga", "small"]
    v.db.set("stt_primary", "giga")
    v.pool.transcribe.side_effect = [RuntimeError(), "который час"]
    assert v.recognize(AUDIO)["backend"] == "small"
    assert [c.args[0] for c in v.pool.transcribe.call_args_list] == ["giga", "small"]
    v.vosk_read.assert_not_called()


def test_abstention_requires_confirmation_and_skips_silence(v):
    v.vosk_read = Mock(return_value={"text": ""})
    assert v.recognize(AUDIO)["confirm_only"]
    assert v.recognize(np.zeros_like(AUDIO)) == {"text": ""}
    assert v.pool.transcribe.call_count == 1


def test_cancel_before_retry(v):
    def fail(*args):
        v.stop()
        raise RuntimeError()

    v.vosk_read.side_effect = fail
    with pytest.raises(InterruptedError):
        v.recognize(AUDIO)
    v.pool.transcribe.assert_not_called()


@pytest.mark.parametrize("mode", ["draft", "continuous"])
def test_legacy_never_switches_identity(v, mode):
    v.db.set("verify", True)
    v.db.set("stt_primary", "giga")
    v.profile.legacy = lambda: True
    with pytest.raises(MemoryError):
        v.recognize(AUDIO, mode)
    v.pool.transcribe.assert_not_called()


def test_selection():
    keys = ["vosk", "small", "giga"]
    prefs = {"mode": "Экономичный", "stt_primary": "giga", "stt_backup": "giga"}
    assert select(prefs, keys) == "giga"
    assert select(prefs, keys, game=True) == "vosk"
    assert backup(prefs, keys, "giga") == "vosk"
    assert backup(prefs, ["small"], "small") is None


def test_non_vosk_uses_both_enrollment_vectors(v):
    v.db.set("stt_primary", "giga")

    def embed(x, result, *, frames):
        assert frames >= 65
        result.update(spk=np.ones(256), spk_frames=frames)

    v.rec.embed = Mock(side_effect=embed)
    out = v.recognize(AUDIO, "enroll")
    assert len(out["spk_noise"]) == 256
    assert v.rec.embed.call_count == 2


def test_remote_cannot_bypass_confirmation():
    from aki.mobile import HTTPException, Mobile

    window = Mock()
    window.voice.recognize.return_value = {
        "text": "открой блокнот",
        "confirm_only": True,
    }
    with pytest.raises(HTTPException) as exc:
        Mobile(window).decode(bytes(16000))
    assert exc.value.status_code == 400
    window.profile.authorize.assert_not_called()
