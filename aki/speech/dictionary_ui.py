"""Local, explicitly confirmed voice corrections. This dialog never runs commands."""

from pathlib import Path
import sqlite3

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
)

from ..core import clean
from . import corrections


class DictionaryDialog(QDialog):
    def __init__(self, window):
        from ..ui import button, column, label, row

        super().__init__(window)
        self.db = window.db
        self.setWindowTitle("AKI  •  Словарь исправлений")
        self.setProperty("transitions", window.property("transitions"))
        self.resize(650, 580)
        layout = column(self, padding=20)
        layout.setSpacing(9)
        layout.addWidget(label("Исправления голоса", "title"))
        layout.addWidget(
            label(
                "Введите две фразы с одинаковым глаголом «открой» или «запусти». "
                "Исправление действует только для этой команды. Перед запуском Аки попросит подтверждение.",
                "muted",
                True,
            )
        )
        self.rules = QListWidget()
        self.rules.setAccessibleName("Сохранённые команды и исправления")
        self.rules.currentRowChanged.connect(self.select)
        layout.addWidget(self.rules, 1)
        self.heard, self.intended = QLineEdit(), QLineEdit()
        for field, title, hint in (
            (self.heard, "Распознано", "Открой дисконт"),
            (self.intended, "Исправление", "Открой Discord"),
        ):
            field.setAccessibleName(title)
            field.setPlaceholderText(hint)
            layout.addWidget(row(label(title), field))
        self.revisions = QComboBox()
        self.revisions.setAccessibleName("История выбранного правила")
        self.revisions.textActivated.connect(self.intended.setText)
        layout.addWidget(row(label("История"), self.revisions))
        self.apply = button("Добавить", self.save, "primary")
        self.delete = button("Удалить", self.remove, "destructive")
        layout.addWidget(
            row(button("Новое правило", self.new), self.delete, None, self.apply)
        )
        self.status = label("", "muted", True)
        layout.addWidget(self.status)
        self.export = button("Экспорт", self.export_file)
        self.clear = button("Сбросить всё", self.reset, "destructive")
        close = button("Закрыть", self.reject)
        layout.addWidget(
            row(
                button("Импорт", self.import_file), self.export, self.clear, None, close
            )
        )
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        self.reload()
        self.finished.connect(self.deleteLater)

    def reload(self, message="", selected=None):
        self.rules.clear()
        self.history = {}
        try:
            self.history = corrections.history(self.db)
        except (ValueError, sqlite3.Error):
            message = (
                "Не удалось открыть словарь. Проверьте доступ или сбросьте правила."
            )
        self.keys = sorted(self.history)
        for key in self.keys:
            self.rules.addItem(f"{key}   →   {self.history[key][-1]}")
        self.export.setEnabled(bool(self.keys))
        self.status.setText(
            message or "Выберите правило для изменения или введите новую пару."
        )
        if selected in self.keys:
            self.rules.setCurrentRow(self.keys.index(selected))
        else:
            self.new()

    def new(self):
        self.rules.setCurrentRow(-1)
        self.select(-1)
        self.heard.setFocus()

    def select(self, index):
        self.key = self.keys[index] if index >= 0 else ""
        self.heard.setReadOnly(bool(self.key))
        self.heard.setText(self.key)
        choices = self.history.get(self.key, [])
        self.intended.setText(choices[-1] if choices else "")
        self.revisions.clear()
        self.revisions.addItems(list(reversed(choices)))
        self.revisions.setEnabled(len(choices) > 1)
        self.delete.setEnabled(bool(self.key))
        self.apply.setText("Сохранить" if self.key else "Добавить")

    def save(self):
        heard = self.key or self.heard.text()
        try:
            corrections.save(
                self.db, heard, self.intended.text(), replace=bool(self.key)
            )
        except ValueError as exc:
            self.status.setText(str(exc))
        except sqlite3.Error:
            self.status.setText("Не удалось сохранить исправление.")
        else:
            self.reload("Правило сохранено на этом компьютере.", clean(heard))

    def confirm(self, question):
        return (
            QMessageBox.question(
                self,
                "Словарь исправлений",
                question,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def remove(self):
        key = self.key
        if key and self.confirm(f"Удалить правило «{key}» и его историю?"):
            try:
                corrections.remove(self.db, key)
            except (ValueError, sqlite3.Error):
                self.status.setText("Не удалось удалить правило.")
            else:
                self.reload("Правило удалено.")

    def reset(self):
        if self.confirm("Удалить все исправления и их историю?"):
            try:
                corrections.reset(self.db)
            except sqlite3.Error:
                self.status.setText("Не удалось очистить словарь.")
            else:
                self.reload("Словарь очищен.")

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Импорт исправлений", "", "JSON (*.json)"
        )
        if not path:
            return
        try:
            with Path(path).open("rb") as file:
                data = file.read(300_001)
            if len(data) > 300_000:
                raise ValueError("Файл словаря слишком большой.")
            text = data.decode("utf-8-sig")
            if self.confirm(
                "Добавить правила из файла? При конфликте текущий словарь сохранится без изменений."
            ):
                corrections.import_json(self.db, text)
                self.reload("Правила импортированы.")
        except (UnicodeError, OSError, sqlite3.Error):
            self.status.setText(
                "Не удалось прочитать словарь. Нужен файл JSON в UTF-8."
            )
        except ValueError as exc:
            self.status.setText(str(exc))

    def export_file(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить текущие пары без истории",
            "AKI-исправления.json",
            "JSON (*.json)",
        )
        if not path:
            return
        try:
            content = corrections.export_json(self.db)
            with Path(path).open("x", encoding="utf-8") as out:
                out.write(content)
        except FileExistsError:
            self.status.setText("Файл уже существует. Выберите новое имя.")
        except (OSError, ValueError, sqlite3.Error):
            self.status.setText("Не удалось сохранить словарь.")
        else:
            self.status.setText("Сохранены текущие пары команд без истории изменений.")
