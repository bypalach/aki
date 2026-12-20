"""Speaker checks must fail closed while reporting the actual failed stage."""

import sys
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki.core import WAKE
from aki.profile import Profile, VoiceError
from aki.storage import Store


@pytest.fixture()
def profile(tmp_path):
    with closing(Store(tmp_path)) as db:
        yield Profile(db)
        assert not db.rows("event")
        assert not db.rows("memory")
        assert not list(tmp_path.rglob("*.wav"))


OWNER, OTHER = np.eye(256, dtype="f")[:2]
AUDIO = np.full(32000, 0.1, dtype="f")
RESULT = {
    "text": "аки который час",
    "result": [{"conf": 1.0}],
    "spk": OWNER,
    "spk_frames": 130,
}


@pytest.mark.parametrize("name", ["Аки", "AKI", "Эй, Аки", "слушай аки", "акки!"])
def test_wake_in_isolation_is_detected_but_authorizes_nothing(profile, name):
    profile.load = Mock(return_value=OWNER)
    wake = {"text": name, "result": [{"conf": 1.0}]}
    assert WAKE.match(profile.wake_text(wake)) and WAKE.fullmatch(
        profile.wake_text(wake)
    )
    assert not profile.authorize(wake)
    probe = profile.probe(AUDIO, wake)
    assert "Имя услышано" in probe
    assert "мало речи" in probe
    assert "не совпал" not in probe
    assert not WAKE.fullmatch(profile.wake_text(RESULT))
    assert WAKE.match(profile.wake_text(RESULT))
    assert profile.authorize(RESULT) == "который час"


def test_wake_alias_is_consistent_in_probe_and_command(profile):
    profile.load = Mock(return_value=OWNER)
    alias = {"text": "окей"}
    request = RESULT | {"text": "окей который час"}
    assert not WAKE.match(profile.wake_text(request))
    assert not WAKE.fullmatch(profile.wake_text(alias))
    assert not profile.authorize(request)
    profile.db.set("okay", True)
    assert WAKE.fullmatch(profile.wake_text(alias))
    assert "Имя услышано" in profile.probe(AUDIO, request)
    assert profile.authorize(request) == "который час"
    assert not WAKE.fullmatch(profile.wake_text({"text": "окейно"}))
    assert not WAKE.match(profile.wake_text({"text": "позови аки"}))


def test_silent_probe_stops_before_comparison(profile):
    profile.load = Mock(side_effect=AssertionError("cannot compare silence"))
    steps = []
    assert "нет сигнала" in profile.probe(
        np.zeros_like(AUDIO), RESULT, step=steps.append
    )
    assert steps == ["SILENCE"]
    profile.load.assert_not_called()


@pytest.mark.parametrize(
    "patch,code,reason",
    [
        ({"spk": OTHER}, "MISMATCH", "не совпал"),
        ({"spk_frames": 64}, "SHORT", "мало речи"),
        ({"spk": None}, "SHORT", "выделить голос"),
        ({"spk": np.ones(128)}, "PROFILE", "модели диктора"),
        ({"result": [{"conf": 0.2}]}, "UNCLEAR", "Повторите"),
    ],
)
def test_diagnostics_distinguish_stages_even_with_manual_button(
    profile, patch, code, reason
):
    profile.load = Mock(return_value=OWNER)
    request = RESULT | {"text": "секретное содержание"} | patch
    with pytest.raises(VoiceError, match=reason) as exc:
        profile.authorize(request, manual=True)
    assert exc.value.code == code
    assert "секретное содержание" not in str(exc.value)
    assert "секретное содержание" not in profile.probe(AUDIO, request)
    assert profile.db.get("verify", True)


@pytest.mark.parametrize("invalid", [float("inf"), float("nan"), 1.01, True, None, "1"])
def test_malformed_confidence_never_passes(profile, invalid):
    profile.load = Mock(return_value=OWNER)
    with pytest.raises(VoiceError) as exc:
        profile.authorize(RESULT | {"result": [{"conf": invalid}]})
    assert exc.value.code == "UNCLEAR"


def test_unavailable_profile_reports_safe_error_and_preserves_record(
    profile, monkeypatch
):
    with pytest.raises(VoiceError, match="не найден") as missing:
        profile.authorize(RESULT)
    assert missing.value.code == "PROFILE"
    protected = b"private-profile-contents"
    profile.path.write_bytes(protected)
    unprotect = Mock(side_effect=RuntimeError("private-profile-contents"))
    monkeypatch.setitem(
        sys.modules, "win32crypt", SimpleNamespace(CryptUnprotectData=unprotect)
    )
    with pytest.raises(VoiceError, match="DPAPI") as unavailable:
        profile.authorize(RESULT)
    assert unavailable.value.code == "PROFILE"
    assert "private-profile-contents" not in str(unavailable.value)
    assert "private-profile-contents" not in profile.probe(AUDIO, RESULT)
    unprotect.side_effect = None
    unprotect.return_value = ("AKI", b"corrupt")
    with pytest.raises(VoiceError, match="формат"):
        profile.authorize(RESULT)
    unprotect.return_value = ("AKI", OWNER.tobytes())
    assert profile.authorize(RESULT) == "который час"
    assert profile.path.read_bytes() == protected


@pytest.mark.parametrize("frames", [None, "200", float("nan"), 65.5])
def test_bad_frames_cannot_be_accepted_as_a_long_recording(profile, frames):
    profile.load = Mock(return_value=OWNER)
    with pytest.raises(VoiceError) as exc:
        profile.authorize(RESULT | {"spk_frames": frames})
    assert exc.value.code == "SHORT"


def test_mandatory_verification_still_works_when_disabled_for_regular_calls(profile):
    profile.db.set("verify", False)
    profile.load = Mock(return_value=OWNER)
    request = RESULT | {"spk": OTHER}
    assert profile.authorize(request) == "который час"
    profile.load.assert_not_called()
    with pytest.raises(VoiceError) as exc:
        profile.authorize(request, require_owner=True)
    assert exc.value.code == "MISMATCH"


def test_invalid_threshold_fails_closed(profile):
    profile.load = Mock(return_value=OWNER)
    profile.db.set("threshold", 1)
    with pytest.raises(VoiceError, match="порог") as exc:
        profile.authorize(RESULT)
    assert exc.value.code == "PROFILE"


@pytest.mark.parametrize("contents", [b"", b"!" * 16385], ids=["empty", "too_large"])
def test_bad_size_does_not_reach_decryption_or_delete_the_profile(
    profile, monkeypatch, contents
):
    unprotect = Mock()
    monkeypatch.setitem(
        sys.modules, "win32crypt", SimpleNamespace(CryptUnprotectData=unprotect)
    )
    profile.path.write_bytes(contents)
    with pytest.raises(VoiceError, match="размер") as exc:
        profile.authorize(RESULT)
    assert exc.value.code == "PROFILE"
    unprotect.assert_not_called()
    assert profile.path.read_bytes() == contents


def test_profile_directory_is_not_treated_as_an_absent_profile(profile):
    profile.path.mkdir()
    with pytest.raises(VoiceError, match="файл профиля") as exc:
        profile.legacy()
    assert exc.value.code == "PROFILE"
    assert profile.path.is_dir()
