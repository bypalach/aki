"""Desktop transcription. Recognition produces a draft, never a submitted command."""

import threading
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QPlainTextEdit,
    QVBoxLayout,
)

from .files import target
from .models import GIGA, valid

BASIC = "Vosk"
KEY = "transcriber"


def save_document(root, name, text):
    """Save only on request. Never overwrite another document."""
    name = name.strip()
    suffix = ".txt"
    if name.lower().endswith(suffix):
        name, suffix = name[:-4].strip(), name[-4:]
    if not name:
        raise ValueError("Укажите имя файла.")
    path = target(root, name + suffix)
    try:
        out = path.open("x", encoding="utf-8")
    except FileExistsError as exc:
        raise ValueError("Выберите другое имя. Этот файл уже существует.") from exc
    try:
        with out:
            out.write(text)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path


class Draft(QDialog):
    """Plain text only, no auto-default buttons or links."""

    def __init__(self, w, text, name):
        from .ui import button, label, row

        super().__init__(w)
        self.setWindowTitle("AKI  •  Расшифровка")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(min(690, w.width() - 36), min(490, w.height() - 36))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)
        self.correct = button("По словарю", self.apply_selection, "chip")
        self.correct.setToolTip(
            "Заменить только выделенное имя или сокращение. Отмена — Ctrl+Z."
        )
        # Four actions in one row force the dialog past 740 px on Windows.
        title = label("ЧЕРНОВИК    /    " + name.upper(), "tag", True)
        layout.addWidget(row(title, None, self.correct))
        self.help = label(
            "Проверьте текст. Отправка и сохранение требуют отдельного действия.",
            "muted",
            True,
        )
        layout.addWidget(self.help)
        self.editor = QPlainTextEdit()
        self.editor.setPlainText(text)
        layout.addWidget(self.editor, 1)
        self.to_entry = button("В строку ввода", self.transfer, "action")
        self.save_button = button("Сохранить TXT", self.save)
        self.save_button.setToolTip(
            "Создать новый файл UTF-8 в папке Documents AKI. Существующие файлы сохранятся."
        )
        self.to_entry.setToolTip(
            "Перенести выделенный фрагмент или весь текст без отправки"
        )
        self.discard = button("Закрыть", self.reject)
        for b in (self.to_entry, self.save_button, self.correct, self.discard):
            b.setAutoDefault(False)
        layout.addWidget(row(self.to_entry, self.save_button, None, self.discard))
        self.editor.setFocus()

    def apply_selection(self):
        import sqlite3

        from .speech.corrections import drafts

        self.help.setToolTip("")
        cursor = self.editor.textCursor()
        selected = cursor.selectedText()
        if not selected or len(selected) > 80 or selected != selected.strip(" ,.!?"):
            self.help.setText("Выделите имя или сокращение без знаков препинания.")
            return
        try:
            replacement = drafts.resolve(self.parentWidget().db, selected)
        except (ValueError, sqlite3.Error):
            self.help.setText("Не удалось прочитать словарь черновиков.")
            return
        if not replacement:
            self.help.setText(
                "Нет правила. Добавьте пару в «Голос» → «Словарь исправлений» → «Имена и сокращения в черновиках»."
            )
            return
        cursor.insertText(replacement)
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()
        self.help.setText("Выделение заменено. Ctrl+Z вернёт исходный текст.")

    def transfer(self):
        self.help.setToolTip("")
        w = self.parentWidget()
        selection = self.editor.textCursor().selectedText()
        text = " ".join((selection or self.editor.toPlainText()).split())
        if not text:
            self.help.setText("Сначала введите текст.")
            return
        previous = w.entry.text()
        combined = (previous + " " if previous else "") + text
        if len(combined) > 4096:
            self.help.setText(
                "В строке помещается до 4 096 символов. Выделите нужный фрагмент."
            )
            return
        w.entry.setText(combined)
        self.accept()
        w.entry.setFocus()

    def save(self):
        self.help.setToolTip("")
        text = self.editor.toPlainText()
        if not text.strip():
            self.help.setText("Сначала введите текст.")
            return
        name, ok = QInputDialog.getText(
            self,
            "Новый TXT в документах AKI",
            "Имя нового файла",
            text="Расшифровка " + datetime.now().strftime("%Y-%m-%d %H-%M-%S"),
        )
        if not ok:
            return
        try:
            path = save_document(self.parentWidget().db.root / "Documents", name, text)
            prefix = "Сохранено • "
            metrics = self.help.fontMetrics()
            available = self.editor.width() - metrics.horizontalAdvance(prefix)
            self.help.setText(
                prefix + metrics.elidedText(str(path), Qt.ElideMiddle, available)
            )
            self.help.setToolTip(str(path))
        except (ValueError, OSError) as exc:
            self.help.setText(str(exc))


class Transcripts:
    def __init__(self, w):
        from .ui import button, label, row

        self.w = w
        self.pool = w.voice.pool
        self.rec = self.pool.giga
        self.cancel = None
        self.mic_ticket = None
        self.mic_button = button("Диктовать", self.mic, "chip", 6)
        self.mic_button.setToolTip(
            "Записать одну фразу в черновик без выполнения команды"
        )
        self.wav = button("Открыть WAV", self.pick, "chip")
        self.wav.setToolTip(
            "WAV PCM16, моно или стерео, 8–96 кГц. Результат откроется в черновике. Для отмены нажмите «Стоп»."
        )
        self.info = label("", "muted", True)
        self.info.hide()
        w.pages[1].addWidget(self.info)
        w.pages[1].addWidget(
            row(
                self.mic_button,
                self.wav,
                None,
                button("Очистить диалог", w.clear_chat, "chip"),
            )
        )

    def selected(self):
        return self.w.db.get(KEY, BASIC)

    def ready(self):
        if self.w.removing_model in ("Речь RU", GIGA):
            self.w.error("Дождитесь окончания удаления голосовой модели.")
            return False
        if self.cancel is not None:
            self.w.error("Дождитесь конца расшифровки или нажмите «Стоп».")
            return False
        if self.selected() == GIGA and not valid(self.rec.root, GIGA):
            self.w.navigate(9)
            self.w.error(
                "Сначала установите GigaAM v4 или выберите Vosk для диктовки и WAV."
            )
            return False
        return True

    def mic(self):
        w = self.w
        if w.engine.sleeping:
            return w.error("Сначала разбудите AKI.")
        if w.microphone != "off":
            return w.error("Перед диктовкой остановите текущее прослушивание.")
        if self.ready():
            w.toggle_mic("draft")

    def stop(self):
        if self.cancel is not None:
            self.cancel.set()
            self.info.setText("Останавливаю расшифровку…")

    def from_mic(self, x, result, ticket):
        if (
            ticket.is_set()
            or ticket is not self.w.voice.cancel
            or self.w.engine.sleeping
        ):
            return
        if self.ready():
            self._run(ticket=ticket, samples=x, basic=result.get("text", ""))

    def pick(self):
        if self.w.microphone in ("draft", "starting"):
            return self.w.error(
                "Перед открытием WAV завершите запись или нажмите «Стоп»."
            )
        if not self.ready():
            return
        path = QFileDialog.getOpenFileName(
            self.w, "Выберите аудиофайл", "", "WAV PCM16 (*.wav)"
        )[0]
        if path and self.ready():
            self._run(path=path)

    def _run(self, *, ticket=None, path=None, samples=None, basic=""):
        w = self.w
        model = self.selected()
        token = threading.Event()
        self.cancel = token
        self.mic_ticket = ticket
        self.mic_button.setEnabled(False)
        self.wav.setEnabled(False)
        w.navigate(1)
        self.info.setText(
            f"{model}   •   Распознаю речь…   •   Для отмены нажмите «Стоп»."
        )
        self.info.show()
        percent = -1

        def progress(n, total):
            nonlocal percent
            value = n * 100 // total
            if value != percent:
                percent = value

                def update():
                    if token is self.cancel and not token.is_set():
                        self.info.setText(
                            f"{model}   •   Готово {value}%   •   Для отмены нажмите «Стоп»."
                        )

                w.bus.post.emit(update)

        def compute():
            if path:
                rec = self.rec if model == GIGA else w.voice.rec
                return rec.transcribe(path, cancel=token, progress=progress)
            return self.pool.dictate(samples, cancel=token) if model == GIGA else basic

        def finish(text, error=None):
            self.cancel = None
            self.mic_ticket = None
            self.mic_button.setEnabled(True)
            self.wav.setEnabled(True)
            self.info.hide()
            if (
                token.is_set()
                or ticket is not None
                and (
                    ticket.is_set() or ticket is not w.voice.cancel or w.engine.sleeping
                )
            ):
                return
            if error:
                return w.error(error)
            if not text or text == "Речь не обнаружена.":
                return w.error("Речь не обнаружена.")
            Draft(w, text, model).open()

        w.job(compute, finish, lambda error: finish(None, error), native=True)
