"""Opt-in Whisper installation and removal, sharing the application's model locks."""

import os
import stat
from contextlib import ExitStack
from threading import Event

import psutil
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QProgressBar

from .. import model_removal as removal
from ..model_ui import _busy, size_label
from ..models import GIGA, _lock, local_directory
from . import whisper_pack as pack


def _snapshot(root, key):
    """Bind the confirmation to exactly the pinned files and identities."""
    root = local_directory(root)
    if root.name not in ("models", "AKI-models") or key not in pack.FILES:
        raise ValueError(removal.UNSAFE)
    folder = root / ("faster-whisper-" + key)
    if not pack.valid(root, key) or os.path.ismount(folder):
        raise ValueError(removal.UNSAFE)
    entries = []
    for path in (folder, *(folder / name for name in pack.FILES[key])):
        info = path.lstat()
        if (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or path.is_symlink()
            or path != folder
            and info.st_nlink != 1
        ):
            raise ValueError(removal.UNSAFE)
        entries.append(
            (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns)
        )
    return removal.LocalCopy(key, folder, pack.SIZES[key], tuple(entries))


def _remove(voice, copy):
    with ExitStack() as stack:
        removal._reserve(stack, _lock)
        removal._reserve(stack, voice.pool.lock)
        if voice.capture and voice.capture.is_alive():
            raise ValueError(removal.BUSY)
        if _snapshot(voice.root, copy.key) != copy:
            raise ValueError(removal.CHANGED)
        if not pack.valid(voice.root, copy.key, full=True):
            raise ValueError("SHA-256 не совпадает. Удаление отменено.")
        voice.pool.backends[copy.key].unload()
        if voice.pool.active == copy.key:
            voice.pool.active = None
        if _snapshot(voice.root, copy.key) != copy:
            raise ValueError(removal.CHANGED)
        removal.recycle(copy.path)


# Planning estimates for a single model, excluding the rest of Windows.
_MEMORY_GIB = {"small": (2, 2), "medium": (4, 5), "large-v3-turbo": (4, 6)}


class WhisperDialog(QDialog):
    percent = Signal(int)

    def __init__(self, window):
        from ..ui import button, column, label, row

        super().__init__(window)
        self.setWindowTitle("AKI  •  Faster-Whisper")
        self.setProperty("transitions", window.property("transitions"))
        self.setMinimumWidth(615)
        self.w = window
        self.running = False
        self.stop = Event()
        layout = column(self, padding=20)
        layout.addWidget(label("Распознавание фраз", "title"))
        layout.addWidget(
            label(
                "Можно установить одну модель. Начните с Small и сравните задержку на своей речи. "
                "Все варианты работают на CPU. CUDA необязательна. Размер загрузки и копии на диске совпадает.",
                "muted",
                True,
            )
        )
        self.rows = {}
        for key in pack.FILES:
            ram, vram = _MEMORY_GIB[key]
            title = label("Whisper " + key, "modelName")
            info = label(
                f"{size_label(pack.SIZES[key])}   ·   MIT   ·   оценка  "
                f"RAM {ram} ГиБ   ·   с CUDA — VRAM {vram} ГиБ",
                "muted",
                True,
            )
            state = label()
            download = button("Скачать", lambda k=key: self.start(k, "download"))
            archive = button("Из ZIP", lambda k=key: self.start(k, "zip"))
            remove = button(
                "В корзину", lambda k=key: self.start(k, "remove"), "destructive"
            )
            layout.addWidget(row(title, None, state))
            layout.addWidget(info)
            layout.addWidget(row(download, archive, remove, None))
            self.rows[key] = (state, download, archive, remove)
        self.status = label("", "muted", True)
        self.progress = QProgressBar()
        self.percent.connect(self.update_progress)
        self.close_button = button("Закрыть", self.reject)
        self.close_button.setDefault(True)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addWidget(row(None, self.close_button))
        self.finished.connect(self.deleteLater)
        self.refresh()

    def refresh(self, message=""):
        busy = self.blocker()
        free = psutil.virtual_memory().available / 1024**3
        for key, (state, download, archive, remove) in self.rows.items():
            exists = pack.valid(self.w.voice.root, key)
            status = "На диске" if exists else "Нет полной копии"
            state.setText(
                status
                + ("  ·  Мало свободной RAM" if free < _MEMORY_GIB[key][0] else "")
            )
            download.setText("Проверить и восстановить" if exists else "Скачать")
            for action in (download, archive, remove):
                action.setAutoDefault(False)
                action.setEnabled(not busy and (action != remove or exists))
        self.progress.hide()
        self.status.setText(
            message
            or busy
            or (
                f"Доступно RAM {free:.1f} ГиБ. "
                "ZIP должен содержать файлы модели в корне. Сетевая загрузка поддерживает продолжение."
            )
        )

    def blocker(self):
        if self.w.quitting or (
            self.w.voice.capture and self.w.voice.capture.is_alive()
        ):
            return removal.BUSY
        return _busy(self.w, GIGA)

    def confirm(self, question):
        box = QMessageBox(self)
        box.setWindowTitle("Faster-Whisper")

        box.setTextFormat(Qt.PlainText)
        box.setText(question)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def start(self, key, mode):
        if self.running or self.blocker():
            return
        voice = self.w.voice
        root = voice.root
        source = copy = None
        size = size_label(pack.SIZES[key])
        if mode == "remove":
            try:
                copy = _snapshot(root, key)
            except (OSError, ValueError, RuntimeError):
                self.refresh(removal.UNSAFE)
                return
            question = (
                f"Переместить Whisper {key} ({size}) в корзину?\n{copy.path}\n"
                "Если модель выбрана основной, включится автоматический выбор."
            )
        else:
            if mode == "zip":
                source, _ = QFileDialog.getOpenFileName(
                    self, "Импорт Whisper " + key, "", "ZIP (*.zip)"
                )
                if not source:
                    return
            origin = "из выбранного ZIP" if source else "с Hugging Face по сети"
            question = f"Проверить Whisper {key} и при необходимости установить {origin}?\n{size}  ·  MIT\n{root}"
        if not self.confirm(question) or self.w.quitting:
            return
        if self.blocker() or voice.root != root:
            self.refresh(removal.BUSY)
            return
        self.running = True
        self.w.removing_model = "Whisper"
        self.stop.clear()
        for _, *buttons in self.rows.values():
            for btn in buttons:
                btn.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.setText("Проверка файлов и SHA-256…")
        self.close_button.setText("Дождитесь проверки" if copy else "Остановить")
        self.close_button.setEnabled(not copy)

        last = -1

        def progress(done, total):
            nonlocal last
            if self.stop.is_set() or self.w.quitting:
                raise InterruptedError()
            value = done * 100 // total
            if value != last:
                last = value
                self.percent.emit(value)

        def work():
            try:
                if copy:
                    _remove(voice, copy)
                else:
                    local_directory(root)
                    with ExitStack() as stack:
                        removal._reserve(stack, voice.pool.lock)
                        if voice.capture and voice.capture.is_alive():
                            raise ValueError(removal.BUSY)
                        if voice.pool.active == key:
                            voice.pool.backends[key].unload()
                            voice.pool.active = None
                        pack.install(root, key, progress, source=source)
            except InterruptedError:
                return "Установка остановлена."
            except ValueError as exc:
                return str(exc)
            return ""

        def finish(error):
            self.running = False
            self.w.removing_model = None
            self.close_button.setEnabled(True)
            self.close_button.setText("Закрыть")
            if copy and not error:
                for pref in ("stt_primary", "stt_backup", "stt_calibrated"):
                    if self.w.db.get(pref) == key:
                        self.w.db.set(pref, "auto")
            self.refresh(
                error
                or (
                    f"Whisper {key} в корзине."
                    if copy
                    else f"Whisper {key} установлена. SHA-256 совпадает."
                )
            )

        self.w.job(
            work,
            finish,
            lambda _: finish(
                "Операция не удалась. Проверьте архив, доступ и свободное место."
            ),
        )

    def update_progress(self, value):
        self.progress.setRange(0, 100)
        self.progress.setValue(value)
        self.status.setText(
            "Проверка SHA-256…" if value == 100 else "Получение файлов…"
        )

    def reject(self):
        if self.running:
            if self.close_button.isEnabled():
                self.stop.set()
                self.close_button.setEnabled(False)
                self.status.setText("Дожидаюсь окончания текущей операции…")
            return
        super().reject()
