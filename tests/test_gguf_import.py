"""Offline GGUF acceptance with tiny pinned fixtures and no network."""

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from aki.models import CAT, Model, import_gguf, valid
from aki.storage import Store

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

KEY = "Qwen3 1.7B"
DATA = b"GGUF" + b"\x06" * (1024 * 1024 + 100)


@pytest.fixture()
def files(tmp_path, monkeypatch):
    source = tmp_path / "Новая модель (1).gguf"
    source.write_bytes(DATA)
    dest = tmp_path / "установка" / CAT[KEY].file
    m = Model(
        dest.name,
        len(DATA),
        hashlib.sha256(DATA).hexdigest(),
        "https://example.invalid/",
    )
    monkeypatch.setitem(CAT, KEY, m)
    monkeypatch.setattr(
        "aki.models.requests.get", Mock(side_effect=AssertionError("network access"))
    )
    return source, dest


def test_pinned_import_and_in_place(files):
    src, dest = files
    counts = []
    assert import_gguf(dest.parent, src, lambda n, total: counts.append(n)) == KEY
    assert valid(dest.parent, KEY, full=True)
    assert counts[0] == 0 and counts[-1] == len(DATA) and counts == sorted(counts)
    assert import_gguf(dest.parent, dest) == KEY
    assert import_gguf(dest.parent, src) == KEY
    assert src.read_bytes() == dest.read_bytes()
    assert list(dest.parent.iterdir()) == [dest]


def test_import_preserves_damaged_weights(files):
    src, dest = files
    dest.parent.mkdir()
    dest.write_bytes(b"prior")
    import_gguf(dest.parent, src)
    assert valid(dest.parent, KEY, full=True)
    assert next(dest.parent.glob("*.damaged-*")).read_bytes() == b"prior"


def test_failed_replacement_rolls_back(files, monkeypatch):
    src, dest = files
    dest.parent.mkdir()
    dest.write_bytes(b"prior")
    monkeypatch.setattr(Path, "replace", Mock(side_effect=PermissionError("busy")))
    with pytest.raises(PermissionError):
        import_gguf(dest.parent, src)
    assert list(dest.parent.iterdir()) == [dest] and dest.read_bytes() == b"prior"


@pytest.mark.parametrize(
    "case", ["sha", "wrong-size", "cancel", "space", "folder", "extension"]
)
def test_rejected_gguf_never_replaces_existing(files, monkeypatch, case):
    src, dest = files
    dest.parent.mkdir()
    dest.write_bytes(b"prior")
    if case == "sha":
        src.write_bytes(b"X" + DATA[1:])
    elif case == "wrong-size":
        src.write_bytes(DATA[:15])
    elif case == "space":
        monkeypatch.setattr(
            "aki.models.shutil.disk_usage", lambda path: SimpleNamespace(free=0)
        )
    elif case == "folder":
        src = src.parent / "folder.gguf"
        src.mkdir()
    elif case == "extension":
        src = src.rename(src.with_suffix(".pt"))

    def progress(count, total):
        if case == "cancel" and count > 0:
            raise InterruptedError

    with pytest.raises(InterruptedError if case == "cancel" else ValueError):
        import_gguf(dest.parent, src, progress)
    assert dest.read_bytes() == b"prior" and list(dest.parent.iterdir()) == [dest]


def test_offline_picker_requires_explicit_activation(
    qtbot, tmp_path, files, monkeypatch
):
    from aki.ui import Window

    src, _ = files
    monkeypatch.setattr("aki.ui.QFileDialog.getOpenFileName", lambda *a: (str(src), ""))
    w = Window(Store(tmp_path / "user"), boot=False)
    qtbot.addWidget(w)
    w.navigate(9)
    w.gguf_button.click()
    assert not w.gguf_button.isEnabled() and not w.pack_button.isEnabled()
    qtbot.waitUntil(lambda: not w.downloading, timeout=6000)
    assert w.llm_choice.currentText() == "Отключена"
    assert w.progress.value() == 100 and "SHA-256" in w.model_status.text()
    assert not w.use_model.isHidden()
    w.use_model.click()
    assert w.db.get("llm") == KEY and w.engine.ai.model is None
    assert w.gguf_button.isEnabled() and w.use_model.isHidden()
