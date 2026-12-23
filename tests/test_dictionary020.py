"""Qt editor for exact corrections without a microphone or network."""

from contextlib import closing

import pytest
from PySide6.QtWidgets import QFileDialog, QWidget

from aki.speech import corrections
from aki.speech.dictionary_ui import DictionaryDialog
from aki.storage import Store


@pytest.fixture
def editor(qtbot, tmp_path):
    with closing(Store(tmp_path)) as db:
        parent = QWidget()
        parent.db = db
        qtbot.addWidget(parent)
        dialog = DictionaryDialog(parent)
        dialog.show()
        yield dialog
        dialog.reject()


def test_confirmed_edits_history_and_deletion(editor, monkeypatch):
    ui = editor
    ui.heard.setText("Открой дисконт")
    ui.intended.setText("Открой Discord")
    ui.apply.click()
    assert ui.heard.isReadOnly() and ui.rules.count() == 1
    ui.intended.setText("Открой хром")
    ui.apply.click()
    assert ui.revisions.count() == 2
    ui.revisions.textActivated.emit(ui.revisions.itemText(1))
    ui.apply.click()
    assert corrections.resolve(ui.db, ui.key) == "открой discord"
    ui.new()
    ui.heard.setText("Открой дисконт")
    ui.intended.setText("Открой Steam")
    ui.apply.click()
    assert "уже есть" in ui.status.text()
    ui.rules.setCurrentRow(0)
    monkeypatch.setattr(ui, "confirm", lambda *_: False)
    ui.delete.click()
    assert ui.rules.count() == 1
    monkeypatch.setattr(ui, "confirm", lambda *_: True)
    ui.delete.click()
    assert not corrections.history(ui.db)
    assert not ui.delete.isEnabled()


def test_import_export_and_reset(editor, monkeypatch, tmp_path):
    ui = editor
    file = tmp_path / "личный словарь.json"
    for method in ("getSaveFileName", "getOpenFileName"):
        monkeypatch.setattr(QFileDialog, method, lambda *_: (str(file), ""))
    monkeypatch.setattr(ui, "confirm", lambda *_: True)
    corrections.save(ui.db, "открой дисконт", "открой дискорд")
    ui.reload()
    ui.export.click()
    assert file.read_text("utf-8") == corrections.export_json(ui.db)
    ui.clear.click()
    assert not corrections.entries(ui.db)
    ui.import_file()
    assert ui.rules.count() == 1
    file.write_text("not json", encoding="utf-8")
    ui.export.click()
    assert file.read_text("utf-8") == "not json"
    ui.import_file()
    assert "JSON" in ui.status.text()
    assert ui.rules.count() == 1
