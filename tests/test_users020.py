import os
import sys
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki.profile import GuestProfile, Profile, VoiceError
from aki.storage import Store

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OWNER, FIRST, SECOND, OTHER = np.eye(256, dtype="f")[:4]
SAMPLE = np.full(64000, 0.1, dtype="f")


def phrase(vector=FIRST, text="аки который час"):
    return {
        "text": text,
        "result": [{"conf": 0.93}],
        "spk": vector,
        "spk_frames": 270,
    }


def register(profile, vector):
    for i in range(1, 4):
        assert profile.enroll(SAMPLE, phrase(vector)) == i
    assert profile.present()


@pytest.fixture
def owner(tmp_path, monkeypatch):
    # Separate DPAPI entropy domains without requiring a Windows user in CI.
    records = {}

    def protect(data, label, entropy, *args):
        blob = str(len(records)).encode("ascii")
        records[(blob, entropy)] = data
        return blob

    def unprotect(blob, entropy, *args):
        return "AKI", records[(blob, entropy)]

    monkeypatch.setitem(
        sys.modules,
        "win32crypt",
        SimpleNamespace(CryptProtectData=protect, CryptUnprotectData=unprotect),
    )
    with closing(Store(tmp_path)) as db:
        profile = Profile(db)
        register(profile, OWNER)
        yield profile
        assert not list(tmp_path.rglob("*.wav"))


def test_opt_in_and_revoke(owner):
    old = owner.path.read_bytes()
    a, b = GuestProfile(owner.db, 1), GuestProfile(owner.db, 2)
    register(a, FIRST)
    register(b, SECOND)
    with pytest.raises(VoiceError, match="не совпал"):
        owner.authorize(phrase())
    a.configure(True, 84)
    b.configure(True, 72)
    for speaker in (FIRST, SECOND):
        result = phrase(speaker)
        assert owner.authorize(result) == "который час"
        assert result["guest"] is True
    a.configure(False, 84)
    with pytest.raises(VoiceError):
        owner.authorize(phrase())
    b.reset()
    assert not b.present() and a.present()
    with pytest.raises(VoiceError):
        owner.authorize(phrase(SECOND))
    assert owner.path.read_bytes() == old
    assert owner.authorize(phrase(OWNER, "аки открой дискорд")) == "открой дискорд"


@pytest.mark.parametrize(
    "extra,options",
    [
        ({"text": "аки открой дискорд"}, {}),
        ({"text": "аки выключи компьютер"}, {}),
        ({"text": "аки время и потом открой браузер"}, {}),
        ({"discord_command": "открой дискорд"}, {}),
        ({"spk_frames": 64}, {}),
        ({"result": [{"conf": 0.1}]}, {}),
        ({"spk": OTHER}, {}),
        ({}, {"require_owner": True}),
        ({}, {"manual": True}),
    ],
)
def test_guest_never_owner(owner, extra, options):
    guest = GuestProfile(owner.db, 1)
    register(guest, FIRST)
    guest.configure(True, 68)
    request = phrase() | extra
    with pytest.raises(VoiceError):
        owner.authorize(request, **options)
    assert "guest" not in request
    with pytest.raises(VoiceError):
        owner.verify_speaker(phrase(), lambda *_: None)


def test_guest_thresholds_and_owner_binding(owner):
    guest = GuestProfile(owner.db, 1)
    register(guest, FIRST)
    guest.configure(True, 81)
    vector = 0.8 * FIRST + 0.6 * OTHER
    with pytest.raises(VoiceError):
        owner.authorize(phrase(vector))
    guest.configure(True, 75)
    assert owner.authorize(phrase(vector)) == "который час"
    owner.db.set("threshold", 90)
    with pytest.raises(VoiceError):
        owner.authorize(phrase(vector))
    register(owner, OWNER)
    with pytest.raises(VoiceError):
        owner.authorize(phrase())
    with pytest.raises(VoiceError):
        guest.configure(True, 75)


def test_guest_ciphertext_cannot_be_substituted(owner):
    guest = GuestProfile(owner.db, 1)
    register(guest, FIRST)
    owner.path.write_bytes(guest.path.read_bytes())
    with pytest.raises(VoiceError, match="DPAPI"):
        owner.load()


def test_guest_quality_and_limits(owner):
    for slot in (0, True, "../owner", 5):
        with pytest.raises(ValueError):
            GuestProfile(owner.db, slot)
    guest = GuestProfile(owner.db, 1)
    with pytest.raises(ValueError):
        guest.enroll(np.zeros_like(SAMPLE), phrase())
    assert guest.enroll(SAMPLE, phrase()) == 1
    with pytest.raises(ValueError, match="отличается"):
        guest.enroll(SAMPLE, phrase(SECOND))
    assert not guest.present()
    assert not guest.settings()[0]


def test_dialog(qtbot, owner, monkeypatch):
    from aki.speech import calibration
    from aki.speech.users_ui import UsersDialog
    from aki.ui import Window

    window = Window(owner.db, boot=False)
    qtbot.addWidget(window)
    dialog = UsersDialog(window)
    dialog.show()
    record = Mock(return_value=(SAMPLE, 48000))
    monkeypatch.setattr(calibration, "record_clip", record)
    monkeypatch.setattr(window.voice, "recognize", lambda x, mode: phrase())
    monkeypatch.setattr(dialog, "confirm", lambda text: False)
    dialog.take()
    record.assert_not_called()
    monkeypatch.setattr(dialog, "confirm", lambda text: True)
    for _ in range(3):
        dialog.take()
        qtbot.waitUntil(lambda: not dialog.busy)
    assert record.call_count == 3 and not dialog.guest.settings()[0]
    dialog.grant()
    qtbot.waitUntil(lambda: not dialog.busy)
    assert dialog.guest.settings()[0]
    window.submit = Mock()
    window.write_answer = Mock()
    window.heard("continuous", SAMPLE, phrase())
    qtbot.waitUntil(lambda: window.write_answer.called)
    window.submit.assert_not_called()
    dialog.revoke()
    assert not dialog.guest.settings()[0]
    dialog.reject()
