"""Offline Qt tests of the model manager. Only the simulated trash is used."""

import hashlib
import zipfile
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QFileDialog, QWidget

from aki.speech import whisper_ui as ui
from aki.speech.backends import Pool
from aki.storage import Store
from aki.ui import Bridge, Window


class Parent(QWidget):
    job = Window.job
    dispatch = Window.dispatch


@pytest.fixture
def dialog(qtbot, tmp_path, monkeypatch):
    with closing(Store(tmp_path)) as db:
        parent = Parent()
        parent.db = db
        parent.bus = Bridge()
        parent.bus.post.connect(parent.dispatch)
        parent.voice = SimpleNamespace(
            root=tmp_path / "models",
            capture=None,
            pool=Pool(tmp_path / "models", None, db),
        )
        parent.removing_model = parent.voice_offer = None
        parent.transcripts = SimpleNamespace(cancel=None)
        parent.quitting = parent.busy = parent.downloading = False
        parent.microphone = "off"
        qtbot.addWidget(parent)
        monkeypatch.setitem(
            ui.pack.FILES,
            "small",
            {"model.bin": (3, hashlib.sha256(b"abc").hexdigest())},
        )
        monkeypatch.setitem(ui.pack.SIZES, "small", 3)
        monkeypatch.setattr(ui.removal, "recycle", Mock())
        dialog = ui.WhisperDialog(parent)
        dialog.show()
        yield dialog
        dialog.reject()


def test_refusal_and_busy_after_consent(dialog, monkeypatch):
    install = Mock()
    monkeypatch.setattr(ui.pack, "install", install)
    monkeypatch.setattr(dialog, "confirm", lambda _: False)
    dialog.rows["medium"][1].click()

    def race(question):
        assert "Hugging Face" in question
        dialog.w.microphone = "once"
        return True

    monkeypatch.setattr(dialog, "confirm", race)
    dialog.rows["medium"][1].click()
    install.assert_not_called()
    assert not dialog.running


def test_offline_import_and_recycling(dialog, monkeypatch, tmp_path, qtbot):
    path = tmp_path / "контроль.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("model.bin", b"abc")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    monkeypatch.setattr(dialog, "confirm", lambda _: True)
    _, _, install, recycle = dialog.rows["small"]
    assert not recycle.isEnabled()
    install.click()
    assert dialog.w.removing_model == "Whisper"
    qtbot.waitUntil(lambda: not dialog.running)
    assert recycle.isEnabled()
    dialog.w.db.set("stt_primary", "small")
    recycle.click()
    qtbot.waitUntil(lambda: not dialog.running)
    ui.removal.recycle.assert_called_once_with(
        dialog.w.voice.root / "faster-whisper-small"
    )
    assert dialog.w.db.get("stt_primary") == "auto"


@pytest.mark.parametrize("change", ["hash", "extra", "swapped", "link"])
def test_only_verified_copies(dialog, change):
    voice = dialog.w.voice
    folder = voice.root / "faster-whisper-small"
    folder.mkdir(parents=True)
    model = folder / "model.bin"
    model.write_bytes(b"xyz" if change == "hash" else b"abc")
    copy = ui._snapshot(voice.root, "small")
    if change == "extra":
        (folder / "personal.txt").touch()
    if change == "link":
        (voice.root / "another").hardlink_to(model)
    if change == "swapped":
        model.rename(voice.root / "original")
        model.write_bytes(b"abc")
    with pytest.raises(ValueError):
        ui._remove(voice, copy)
    ui.removal.recycle.assert_not_called()


def test_cancel_keeps_dialog_alive(dialog, monkeypatch, qtbot):
    monkeypatch.setattr(dialog, "confirm", lambda _: True)

    def transfer(root, key, progress, source):
        assert dialog.stop.wait(3)
        progress(0, 1)

    monkeypatch.setattr(ui.pack, "install", transfer)
    dialog.rows["small"][1].click()
    dialog.reject()
    qtbot.waitUntil(lambda: not dialog.running)
    assert dialog.isVisible()
    assert "остановлена" in dialog.status.text()
