"""Regression tests for offline installation, cancellation and Unicode models."""

from contextlib import closing
import hashlib
from pathlib import Path
from unittest.mock import Mock
import zipfile

import pytest

from aki.models import CAT, FILES, SPEECH_PACK, Model, prepare_folder, model_root, valid
from aki.speech_pack import install_pack
from aki.storage import Store


@pytest.fixture
def speech(tmp_path, monkeypatch):
    """Small data, real hashes, same directory/file mix as the four pinned models."""
    monkeypatch.setattr(
        "aki.speech_pack.check_ru", Mock()
    )  # synthetic files, not a real Vosk model
    data = {}
    for i, k in enumerate(SPEECH_PACK):
        body = f"speech model {i}".encode()
        sha = hashlib.sha256(body).hexdigest()
        m = Model(f"test-model{i}", len(body), sha, "https://example.invalid")
        monkeypatch.setitem(CAT, k, m)
        suffix = "/dir/file" if i < 2 else ""
        if suffix:
            monkeypatch.setitem(FILES, m.file, {suffix[1:]: (len(body), sha)})
        data[f"models/{m.file}{suffix}"] = body
    return data


def archive(tmp_path, data):
    file = tmp_path / "набор AKI.zip"
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as z:
        for filename, body in data.items():
            z.writestr(filename, body)
    return file


def test_offline(tmp_path, speech, monkeypatch):
    get = Mock(side_effect=AssertionError("unexpected network request"))
    monkeypatch.setattr("requests.get", get)
    path = tmp_path / "Владелец Аки"
    progress = []
    z = archive(tmp_path, speech)
    install_pack(path, z, lambda n, total: progress.append((n, total)))
    assert len(progress) == 4 and progress[-1][0] == progress[-1][1]
    assert all(valid(path, k, full=True) for k in SPEECH_PACK)
    install_pack(path, z)
    assert not list(path.glob("*.damaged-*"))
    get.assert_not_called()


@pytest.mark.parametrize(
    "error", ["bad-size", "missing", "outside", "sha", "broken", "extra", "duplicate"]
)
def test_reject_before_commit(tmp_path, speech, error):
    dest = tmp_path / "models"
    dest.mkdir()
    old = dest / CAT[SPEECH_PACK[-1]].file
    old.write_bytes(b"existing")
    key = next(reversed(speech))
    if error == "bad-size":
        speech[key] += b"!"
    if error == "missing":
        del speech[key]
    if error == "outside":
        speech["../outside"] = b"new"
    if error == "extra":
        speech["models/extra.py"] = b"new"
    if error == "sha":
        speech[key] = b"!" * len(speech[key])
    z = archive(tmp_path, speech)
    if error == "duplicate":
        with zipfile.ZipFile(z, "a") as out, pytest.warns(UserWarning):
            out.writestr(key, speech[key])
    if error == "broken":
        z.write_bytes(b"No")
    with pytest.raises(ValueError):
        install_pack(dest, z)
    assert list(dest.iterdir()) == [old] and old.read_bytes() == b"existing"
    assert not (tmp_path / "outside").exists()


def test_cancel_mid_unpack(tmp_path, speech):
    def cancel(n, _):
        if n > 20:
            raise InterruptedError("stop")

    dest = tmp_path / "models"
    with pytest.raises(InterruptedError):
        install_pack(dest, archive(tmp_path, speech), cancel)
    assert not list(dest.iterdir())


def test_commit_rollback(tmp_path, speech, monkeypatch):
    dest = tmp_path / "models"
    dest.mkdir()
    old = dest / CAT[SPEECH_PACK[0]].file
    old.mkdir()
    (old / "test.txt").write_text("saved")
    fail_at = dest / CAT[SPEECH_PACK[2]].file
    fail_at.write_bytes(b"old")
    rename = Path.rename

    def fail_one(path, to):
        if to == fail_at and path.name == to.name:
            raise OSError("disk failure")
        return rename(path, to)

    monkeypatch.setattr(Path, "rename", fail_one)
    with pytest.raises(OSError):
        install_pack(dest, archive(tmp_path, speech))
    assert (old / "test.txt").read_text() == "saved"
    assert fail_at.read_bytes() == b"old"
    assert set(dest.iterdir()) == {old, fail_at}


def test_folder_choice_and_disconnected_drive(tmp_path):
    from aki.assistant import create
    from aki.voice import Voice

    parent = tmp_path / "Другой диск"
    parent.mkdir()
    path = prepare_folder(parent)
    assert path == parent / "AKI-models" and prepare_folder(path) == path
    with closing(Store(tmp_path / "profile")) as db:
        db.set("model_directory", str(path))
    with closing(Store(tmp_path / "profile")) as db:
        assert model_root(db) == path
        assert create(db).ai.models_root == path
        assert Voice(db, None, None, None).rec.root == path
        path.rmdir()
        assert model_root(db) == db.root / "models"
        assert "недоступна" in db.rows("event")[0][1]
    with pytest.raises(ValueError):
        prepare_folder("../relative")


def test_checked_torch_stream(tmp_path, monkeypatch):
    import sys
    import numpy as np
    from aki.voice import Voice

    with closing(Store(tmp_path / "Профиль с пробелами")) as db:
        v = Voice(db, None, None, None)
        v.root.mkdir()
        tts = v.root / "v4_ru.pt"
        tts.write_bytes(b"model")
        torch = Mock()
        monkeypatch.setitem(sys.modules, "torch", torch)
        with pytest.raises(ValueError):
            v.render("Голос")
        torch.package.PackageImporter.assert_not_called()
        monkeypatch.setitem(
            CAT,
            "Silero TTS",
            Model(
                tts.name,
                5,
                hashlib.sha256(b"model").hexdigest(),
                "https://example.invalid",
            ),
        )

        def load(f):
            assert f.tell() == 0 and f.read() == b"model"
            importer = Mock()
            importer.load_pickle.return_value.apply_tts.return_value.numpy.return_value = np.ones(
                80
            )
            return importer

        torch.package.PackageImporter.side_effect = load
        assert v.render("Привет").size == 80 and v.render("Мир").size == 80
        torch.package.PackageImporter.assert_called_once()


def test_explain_old_pack_without_installation(tmp_path):
    old = tmp_path / "old.zip"
    with zipfile.ZipFile(old, "w") as z:
        z.writestr("models/vosk-model-spk-0.4/final.raw", "legacy")
    with pytest.raises(ValueError, match="WeSpeaker"):
        install_pack(tmp_path / "models", old)
    assert not (tmp_path / "models" / CAT["Диктор"].file).exists()
