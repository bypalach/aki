"""Qt application shell. Only the GUI thread touches widgets."""

import os, threading, time
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, Signal, Slot, QObject, QSize, QUrl
from PySide6.QtGui import QIcon, QDesktopServices, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QMainWindow,
    QVBoxLayout,
    QHBoxLayout,
    QBoxLayout,
    QSizePolicy,
    QLabel,
    QPushButton,
    QScrollArea,
    QComboBox,
    QSpinBox,
    QLineEdit,
    QTextBrowser,
    QListWidget,
    QListWidgetItem,
    QDialog,
    QMessageBox,
    QSystemTrayIcon,
    QMenu,
    QFileDialog,
    QInputDialog,
    QProgressBar,
    QFrame,
)
from .art import Core, Floating, MicLight, VoiceBars, icon, state_caption
from .motion import (
    CommandLine,
    MotionButton,
    MotionLabel,
    PageStack,
    PreferenceSwitch,
    RailLight,
)
from .core import WAKE, clean, activate
from . import diagnostics as diag
from .storage import Store, SECRET
from .basic import safe_url, number
from .voice import REQUEST_SECONDS, Voice, devices
from . import audio_status
from .audio_status import Issue
from .profile import DEFAULT_THRESHOLD, VoiceError
from .voice_log import log_command, phrase_rows
from .command_speech import review, still_matches, Proposal, plain
from .hardware import discover, MODES, detailed
from .models import (
    CAT,
    check_ru,
    SPEECH_PACK,
    GIGA,
    valid,
    prepare_folder,
    import_gguf,
    install as download_model,
)
from .model_removal import MIC_MODELS
from .model_ui import ModelRow, request_removal
from .offline import bundled, zip_keys
from .speech_pack import install_pack
from .giga_pack import install_archive
from .transcript_ui import BASIC, KEY as TRANSCRIBER, Transcripts

PAGES = [
    "Главная",
    "Диалоги",
    "Голосовые команды",
    "Сценарии",
    "Память",
    "Личность",
    "Голос",
    "Состояние ПК",
    "Устройства",
    "Модели ИИ",
    "Обновления",
    "Настройки",
    "Журнал событий",
]
ROLES = [
    "Стандартный",
    "Серьёзный",
    "Саркастичный",
    "Дружелюбный",
    "Минималистичный",
    "Пользовательский",
]


def label(text="", name="", wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return w


def button(text, fn, name="", glyph=None):
    w = MotionButton(text)
    w.setObjectName(name)
    w.clicked.connect(lambda checked=False: fn())
    if glyph is not None:
        w.setIcon(icon(glyph, "#ffffff"))
    return w


def row(*items):
    w = QWidget()
    l = QHBoxLayout(w)
    l.setContentsMargins(0, 0, 0, 0)
    l.setSpacing(10)
    for item in items:
        if item is None:
            l.addStretch()
        else:
            l.addWidget(item)
    return w


def divider():
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def column(parent=None, padding=0):
    l = QVBoxLayout(parent)
    l.setSpacing(13)
    l.setContentsMargins(padding, padding, padding, padding)
    return l


class Bridge(QObject):
    post = Signal(object)
    event = Signal(str, object)
    levels = Signal(list)
    output = Signal(int, float, list)
    prepare_capture = Signal(object)
    restore_capture = Signal()


class Window(QMainWindow):
    def __init__(self, db=None, boot=True):
        super().__init__()
        self.db = db or Store()
        diag.trace(self.db, "START")
        diag.trace(self.db, "MIC_OFF")
        self.setWindowTitle("AKI  •  Локальный помощник")
        self.setMinimumSize(740, 470)
        available = QApplication.primaryScreen().availableGeometry() if boot else None
        self.resize(
            min(1280, available.width() - 32) if available else 1280,
            min(800, available.height() - 60) if available else 800,
        )
        self.setWindowIcon(icon(13, "#eb96b2", 48))
        self.bus = Bridge(self)
        self.bus.post.connect(self.dispatch, Qt.QueuedConnection)
        self.bus.prepare_capture.connect(self.prepare_capture, Qt.QueuedConnection)
        self.bus.restore_capture.connect(self.restore_capture, Qt.QueuedConnection)
        self.capture_timer = QTimer(self)
        self.capture_timer.setSingleShot(True)
        self.capture_timer.timeout.connect(self.allow_capture)
        self.capture_gate = None
        self.hidden_for_capture = []
        self.bus.event.connect(self.event_received)
        self.bus.levels.connect(self.levels)
        self.bus.output.connect(self.playback_levels)
        from .assistant import create

        self.engine = create(self.db, self.confirm)
        self.engine.catalog.updated = lambda data: self.bus.event.emit("catalog", data)
        self.scenarios = self.engine.scenarios
        self.voice = Voice(
            self.db,
            self.bus.event.emit,
            self.bus.levels.emit,
            self.heard,
            output_meter=self.bus.output.emit,
        )
        self.profile = self.voice.profile
        self.engine.register(
            "record",
            r"(?:включи диктофон|запиши звук) на (\d{1,3}|[а-я]+(?: [а-я]+)?) секунд[уы]?",
            lambda m: self.voice.record(int(m[1]) if m[1].isdigit() else number(m[1])),
            "Включи диктофон на 30 секунд",
            3,
        )
        self.engine.state = lambda s: self.bus.event.emit("state", s)
        self.engine.stop = self.voice.stop
        self.last_game = False
        self.high_since = None
        self.last_alert = 0
        self.next_poll = 0
        self.warned = set()
        self.engine.mute = self.hard_mute
        self.engine.capture_screen = self.capture_screen
        self.microphone = "off"
        self.input_issue = None
        self.mic_snapshot = ("off", None)
        self.audio_stamp = None
        self.audio_refreshing = False
        self.audio_pending = False
        self.next_audio_check = 0
        self.probe_pending = False
        self.audio = []
        self.hardware = {}
        self.floating = Floating(self.restore)
        self.destroyed.connect(self.floating.deleteLater)
        from PySide6.QtCore import QByteArray

        for win, key in ((self, "window_geometry"), (self.floating, "widget_geometry")):
            saved = self.db.get(key)
            if saved:
                win.restoreGeometry(QByteArray.fromBase64(saved.encode()))
        self.recent_voice = ("", 0)
        self.busy = False
        self.turn = 0
        self.stopped_turn = -1
        self.live_span = None
        self.quitting = False
        self.speech_tool = None
        self.voice_offer = None
        self.pending_voice_preference = None
        self.tray = None
        self.nav = []
        self.pages = []
        self.build()
        self.navigate(0)
        self.refresh()
        self.shortcut = QShortcut(QKeySequence("Escape"), self)
        self.shortcut.activated.connect(self.stop_work)
        self.notice_timer = QTimer(self)
        self.notice_timer.setSingleShot(True)
        self.notice_timer.timeout.connect(self.notice.hide)
        self.error_timer = QTimer(self)
        self.error_timer.setSingleShot(True)
        self.error_timer.timeout.connect(self.end_error)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        if boot:
            self.timer.start(1000)
            self.check_existing_ru()
            self.setup_tray()
            # Audio selectors must not wait for WMI, GPU probes or llama.cpp.
            self.refresh_audio()
            if self.db.get("check_start", False) and self.db.get("repo"):
                self.check_updates()
            self.job(
                lambda: discover(
                    self.voice.root if self.voice.root.is_dir() else self.db.root
                ),
                self.detected,
            )
            self.job(self.engine.catalog.refresh, self.found)
            self.setup_hotkeys()
            from .onboarding import startup

            QTimer.singleShot(0, self, lambda: startup(self))

    @Slot(object)
    def dispatch(self, fn):
        if not self.quitting:
            fn()

    def job(self, fn, done=lambda v: None, failed=None, *, native=False):
        def worker():
            try:
                value = fn()
                callback = lambda: done(value)
            except Exception as exc:
                message = str(exc) or type(exc).__name__
                callback = lambda: (failed or self.error)(message)
            if not self.quitting:
                try:
                    self.bus.post.emit(callback)
                except RuntimeError:
                    pass

        # CPython must not tear down native speech libraries while a worker
        # is still inside ONNX Runtime. Joining happens outside the Qt loop.
        thread = threading.Thread(target=worker, daemon=not native)
        thread.start()
        return thread

    def error(self, text):
        # Asynchronous audio and download errors must not erase a text answer.
        self.set_state("Ошибка")
        self.notice.setText(text[:200])
        self.notice.show()
        self.notice_timer.start(8000)
        self.error_timer.start(2000)

    def end_error(self):
        if not self.quitting and self.core.state == "Ошибка":
            self.set_state("Ожидание")

    def confirm(self, level, s):
        result = []
        done = threading.Event()

        def ask():
            try:
                self.restore()
                box = QMessageBox(self)
                box.setWindowTitle("Подтверждение на компьютере")
                box.setTextFormat(Qt.PlainText)
                box.setText(f"Уровень {level}  •  Разрешить действие?\n\n{s}")
                box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                box.setDefaultButton(QMessageBox.No)
                QTimer.singleShot(30000, box, box.reject)
                result.append(box.exec() == QMessageBox.Yes)
            finally:
                done.set()

        self.bus.post.emit(ask)
        return done.wait(35) and bool(result and result[0])

    @Slot(object)
    def prepare_capture(self, ready):
        if self.quitting or self.engine.cancel.is_set():
            ready.set()
            return
        self.capture_gate = ready
        self.hidden_for_capture = [w for w in (self, self.floating) if w.isVisible()]
        for window in self.hidden_for_capture:
            window.hide()
        self.capture_timer.start(250)

    @Slot()
    def allow_capture(self):
        if self.capture_gate is not None:
            self.capture_gate.set()

    @Slot()
    def restore_capture(self):
        self.capture_timer.stop()
        self.capture_gate = None
        if not self.quitting:
            for window in self.hidden_for_capture:
                window.show()
        self.hidden_for_capture.clear()

    def capture_screen(self):
        """Keep the timer and all window references on the Qt thread."""
        from PIL import ImageGrab

        ready = threading.Event()
        self.bus.prepare_capture.emit(ready)
        try:
            if not ready.wait(4):
                raise ValueError("Не удалось подготовить снимок.")
            if self.quitting or self.engine.cancel.is_set():
                raise InterruptedError
            return ImageGrab.grab()
        finally:
            self.bus.restore_capture.emit()

    def build(self):
        base = QWidget()
        self.setCentralWidget(base)
        layout = QHBoxLayout(base)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        rail = self.rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(210)
        left = column(rail, 15)
        left.setContentsMargins(15, 18, 15, 22)
        left.setSpacing(5)
        mark = label()
        mark.setPixmap(icon(13, "#eb96b2", 31).pixmap(31, 31))
        self.brand = label("AKI", "brand")
        self.nav_text = [self.brand]
        logo = row(mark, self.brand, None)
        logo.layout().setContentsMargins(5, 0, 0, 0)
        logo.layout().setSpacing(7)
        left.addWidget(logo)
        left.addSpacing(31)
        scroll = self.navigation = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        navbox = QWidget()
        self.rail_light = RailLight(navbox)
        nav = column(navbox)
        nav.setSpacing(5)
        for i, name in enumerate(PAGES):
            if i in (0, 4, 7):
                nav.addSpacing(4 if i == 0 else 22)
                title = label(
                    ["  ПРОСТРАНСТВО", "  ПРОФИЛЬ", "  СИСТЕМА"][(0, 4, 7).index(i)],
                    "tag",
                )
                self.nav_text.append(title)
                nav.addWidget(title)
                title.setFixedHeight(16)
            b = button(name, lambda i=i: self.navigate(i), "nav")
            b.setAccessibleName(name)
            b.setToolTip(name)
            b.setCheckable(True)
            b.setFixedHeight(35)
            b.setIconSize(QSize(18, 18))
            b.dot = QFrame(b)
            b.dot.setAttribute(Qt.WA_TransparentForMouseEvents)
            b.dot.setGeometry(11, 14, 7, 7)
            self.nav.append(b)
            nav.addWidget(b)
        nav.addStretch()
        scroll.setWidget(navbox)
        left.addWidget(scroll, 1)
        self.owner = label("", "muted")
        owner_mark = QFrame()
        owner_mark.setFixedSize(9, 9)
        owner_mark.setStyleSheet("background:#b96584;border-radius:3px")
        owner_row = row(owner_mark, self.owner)
        self.owner.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        owner_row.layout().setContentsMargins(10, 6, 2, 5)
        left.addWidget(divider())
        self.nav_text.append(owner_row)
        left.addWidget(owner_row)
        layout.addWidget(rail)
        box = QWidget()
        right = self.layout_right = column(box, 28)
        self.heading = MotionLabel("", "title")
        self.bars = VoiceBars(self.floating.envelope)
        self.mic_status = label("●  Микрофон выключен", "muted")
        self.clock = label(datetime.now().strftime("%H:%M"), "muted")
        self.clock.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.clock.setMinimumWidth(54)
        widget_button = button("Виджет", self.toggle_widget, "chip")
        widget_button.setFixedHeight(29)
        right.addWidget(
            row(
                self.heading,
                self.bars,
                None,
                self.mic_status,
                widget_button,
                self.clock,
            )
        )
        right.addWidget(divider())
        self.notice = label("", "muted", True)
        self.notice.hide()
        right.addWidget(self.notice)
        self.stack = PageStack()
        right.addWidget(self.stack, 1)
        layout.addWidget(box, 1)
        for i in range(len(PAGES)):
            w = QWidget()
            l = column(w, 4)
            self.pages.append(l)
            if i in (0, 1):
                self.stack.addWidget(w)
            else:
                area = QScrollArea()
                area.setWidgetResizable(True)
                area.setWidget(w)
                self.stack.addWidget(area)
        home = self.pages[0]
        home.setContentsMargins(0, 0, 0, 5)
        self.core = Core(envelope=self.floating.envelope)
        self.state_text = MotionLabel("Ожидание", "state")
        self.mic_caption = label("Микрофон выключен")
        self.mic_light = MicLight(self.core)
        self.mic_pill = row(self.mic_light, self.mic_caption)
        self.mic_pill.setObjectName("micPill")
        self.mic_pill.setProperty("active", False)
        self.mic_pill.layout().setContentsMargins(13, 2, 13, 2)
        self.mic_pill.layout().setSpacing(5)
        self.mic_pill.setFixedHeight(33)
        self.reply = label("", "", True)
        self.reply.setStyleSheet("font-size:17px;color:#dac8db")
        self.reply.setMaximumHeight(86)
        for w in (self.state_text, self.reply):
            w.setAlignment(Qt.AlignCenter)
        home.addWidget(self.core, 1)
        home.addWidget(self.state_text)
        self.background_button = button(
            "По имени в фоне", self.toggle_background, "chip"
        )
        self.background_button.setToolTip(
            "Оставляет микрофон включённым, в том числе в трее. Повторное нажатие полностью отключает его."
        )
        home.addWidget(row(None, self.mic_pill, self.background_button, None))
        home.addWidget(self.reply)
        self.shortcuts_row = row(
            None,
            *[
                button(t, lambda s=t: self.submit(s), "chip")
                for t in ("Который час?", "Состояние ПК", "Что ты обо мне помнишь?")
            ],
            None,
        )
        for b in self.shortcuts_row.findChildren(QPushButton):
            b.setMinimumWidth(
                [113, 134, 222][self.shortcuts_row.layout().indexOf(b) - 1]
            )
            b.setFixedHeight(34)
        home.addWidget(self.shortcuts_row)
        self.dialog = QTextBrowser()
        self.dialog.setOpenExternalLinks(False)
        self.dialog.setOpenLinks(False)
        self.pages[1].addWidget(self.dialog)
        self.keep_dialog = self.pref(
            1,
            "Сохранять следующие 3 пары реплик с локальным ИИ под защитой Windows",
            "keep_dialog",
            False,
            after=self.clear_context,
        )
        self.keep_dialog.setEnabled(os.name == "nt")
        if os.name != "nt":
            self.keep_dialog.setToolTip("Для защиты истории нужна Windows с DPAPI.")
        self.transcripts = Transcripts(self)
        for item in self.engine.chat.snapshot()[1]:
            author = "Вы" if item["role"] == "user" else "AKI"
            self.dialog.insertPlainText(author + "   •   " + item["content"] + "\n")

        self.entry = CommandLine()
        self.entry.setObjectName("command")
        self.entry.setPlaceholderText("Напишите команду или задайте вопрос…")
        self.entry.returnPressed.connect(self.send)
        self.mic_button = button("Говорить", self.toggle_mic, "action")
        self.controls = row(
            self.entry,
            button("Отправить", self.send),
            self.mic_button,
            button("Стоп", self.stop_work),
        )
        self.control_line = divider()
        right.addWidget(self.control_line)
        for b in self.controls.findChildren(QPushButton):
            b.setStyleSheet("font-weight:600;font-size:13px")
        right.addWidget(self.controls)
        self.commands_page()
        self.memory_page()
        self.settings_pages()
        self.model_page()
        self.extras()
        for l in self.pages[2:]:
            l.addStretch()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "shortcuts_row"):
            return
        compact = self.width() < 1020
        short = self.height() < 675
        self.rail.setFixedWidth(80 if compact else 210)
        for item in self.nav_text:
            item.setVisible(not compact)
        self.update_rail()
        pad = 12 if short else 18 if compact else 37
        self.layout_right.setContentsMargins(
            pad, 10 if short else 26, pad, 12 if short else 38
        )
        self.layout_right.setSpacing(6 if short else 14 if compact else 19)
        if hasattr(self, "model_actions"):
            self.fit_model_actions()
        self.pages[0].setSpacing(5 if short else 13)
        self.state_text.setStyleSheet("font-size:24px" if short else "")
        self.reply.setMinimumHeight(0 if short else 30)
        self.reply.setMaximumHeight(48 if short else 86)
        for child, wide, narrow in zip(
            self.controls.findChildren(QPushButton), (110, 143, 102), (104, 113, 79)
        ):
            child.setMinimumWidth(narrow if compact else wide)
            child.setFixedHeight(40 if short else 47)
        self.entry.setFixedHeight(40 if short else 47)
        self.shortcuts_row.setVisible(self.height() >= 580)
        self.entry.setPlaceholderText(
            "Команда…" if self.width() < 920 else "Напишите команду или задайте вопрос…"
        )

    def greeting(self):
        h = datetime.now().hour
        return (
            (
                "Доброе утро"
                if 5 <= h < 12
                else "Добрый день"
                if 12 <= h < 18
                else "Добрый вечер"
                if 18 <= h < 23
                else "Доброй ночи"
            )
            + ", "
            + self.db.get("owner", "Палач")
            + "."
        )

    def update_rail(self):
        compact = self.rail.width() < 100
        for i, b in enumerate(self.nav):
            b.setText("" if compact else PAGES[i])
            b.setStyleSheet("padding-left:15px" if compact else "padding-left:29px")
            b.dot.setVisible(not compact)
            b.dot.setStyleSheet(
                "border-radius:2px;background:"
                + ("#e396b2" if b.isChecked() else "#71677e")
            )
            b.setIcon(
                icon(i, "#e898b7" if b.isChecked() else "#b7aec2")
                if compact
                else QIcon()
            )

    def clear_wake_preview(self):
        self.wake_preview_timer.stop()
        self.probe_info.setText("Текст проверки скрыт. Команда не выполнялась.")

    def navigate(self, i):
        if i != 6 and self.wake_preview_timer.isActive():
            self.clear_wake_preview()
        self.stack.switch(i)
        self.rail_light.select(self.nav[i])
        self.navigation.ensureWidgetVisible(self.nav[i], 0, 5)
        self.bars.setVisible(i != 0 and self.core.state == "Ответ")
        self.heading.setText(PAGES[i])
        for j, b in enumerate(self.nav):
            b.setChecked(i == j)
        self.update_rail()
        self.mic_status.setVisible(i != 0)
        self.control_line.setVisible(i in (0, 1))
        self.controls.setVisible(i in (0, 1))
        if i == 7:
            self.job(lambda: detailed(self.db.root), self.metrics.setText)
        if i in (4, 12):
            self.refresh()

    def send(self):
        text = self.entry.text()
        if self.submit(text) is not False:
            self.entry.clear()

    def stop_work(self):
        diag.trace(self.db, "STOP")
        self.dismiss_offer()
        self.transcripts.stop()
        self.stopped_turn = self.turn
        self.engine.cancel.set()
        if self.downloading:
            self.cancel_download.set()
        if self.capture_gate is not None:
            self.allow_capture()
            self.restore_capture()
        if self.busy:
            # Detach first: native loads/stream reads may return long after Stop.
            self.turn += 1
            self.busy = False
            self.engine.partial = None
            self.write_answer("Отменено.", True)
        self.notice.hide()
        self.set_state("Ожидание")
        self.voice.stop()
        if self.microphone in (
            "level",
            "record",
            "wake_test",
            "probe",
            "enroll",
            "once",
            "starting",
            "draft",
        ):
            self.hard_mute()

    def write_answer(self, answer, final):
        """Replace only this turn's live text. Qt positions count UTF-16 units."""
        cursor = self.dialog.textCursor()
        if self.live_span:
            start, end = self.live_span
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.KeepAnchor)
        else:
            cursor.movePosition(QTextCursor.End)
            start = cursor.position()
        cursor.insertText("AKI   •   " + answer + ("\n\n" if final else ""))
        self.live_span = None if final else (start, cursor.position())
        self.dialog.setTextCursor(cursor)
        self.dialog.ensureCursorVisible()
        self.reply.setText(answer[:165] + ("…" if len(answer) > 165 else ""))
        if len(answer) > 165 and self.stack.currentIndex() == 0:
            self.navigate(1)

    def stream_answer(self, turn, answer):
        if self.busy and turn == self.turn and not self.engine.cancel.is_set():
            self.write_answer(answer, False)

    def submit(self, text, source="local"):
        if not text.strip():
            return
        immediate = clean(activate(text, True))
        if immediate in ("стоп", "отмени команду", "отмена", "остановись"):
            self.stop_work()
            return
        if immediate in ("замолчи", "тихо", "хватит говорить"):
            self.voice.stop()
            return
        if immediate in ("отключи микрофон", "выключи микрофон"):
            self.hard_mute()
            self.reply.setText("Микрофон отключён.")
            return
        if self.busy:
            diag.trace(self.db, "BUSY")
            self.error(
                "Команда выполняется. Нажмите «Стоп» или Esc, чтобы отменить её."
            )
            return False
        if SECRET.search(text):
            return self.error("Не передавайте секреты помощнику.")
        voice_epoch, voice_input = self.voice.begin_turn()
        self.busy = True
        self.notice.hide()
        self.turn += 1
        turn = self.turn
        self.engine.partial = lambda value: self.bus.post.emit(
            lambda: self.stream_answer(turn, value)
        )
        self.set_state("Обработка")
        self.dialog.moveCursor(QTextCursor.End)
        self.dialog.insertPlainText("Вы   •   " + text + "\n")

        def finished(answer):
            if turn != self.turn:
                return
            self.busy = False
            self.engine.partial = None
            self.write_answer(answer, True)
            self.set_state("Ожидание")
            conversation = 0
            if (
                source == "voice"
                and self.microphone == "continuous"
                and voice_epoch == self.voice.epoch
                and not voice_input.is_set()
                and not self.engine.sleeping
                and not self.engine.cancel.is_set()
            ):
                seconds = self.db.get("dialog_seconds", 0)
                if (
                    type(seconds) is int
                    and 3 <= seconds <= 30
                    and self.db.get("verify", True)
                ):
                    conversation = seconds

            if (
                (
                    self.voice.speech_enabled()
                    or clean(activate(text, True)).startswith("прочитай")
                )
                and answer
                and not self.engine.cancel.is_set()
                and not self.engine.sleeping
            ):
                if self.voice.can_speak():
                    if conversation:
                        self.voice.speak(answer, conversation=conversation)
                        conversation = 0
                    else:
                        self.voice.speak(answer)
                elif immediate.startswith("прочитай"):
                    self.error(
                        "Для чтения вслух установите Silero TTS или выберите голос Windows."
                    )
            if conversation:
                self.voice.invite(
                    conversation, epoch=voice_epoch, input_lost=voice_input
                )
            self.refresh()

        def perform():
            def permitted():
                return (
                    not self.quitting
                    and turn == self.turn
                    and turn != self.stopped_turn
                )

            if not permitted():
                return "Отменено."
            if not self.engine.lock.acquire(timeout=0.35):
                if not permitted():
                    return "Отменено."
                # Only stateless, built-in, level-one answers may bypass an occupied lock.
                # Do not reset the original cancellation token or enqueue another action.
                return self.engine.quick_reply(text, source)
            try:
                if not permitted():
                    return "Отменено."
                return self.engine.run(text, source, permit=permitted)
            finally:
                self.engine.lock.release()

        self.job(
            perform,
            finished,
            lambda msg: finished("Ошибка • " + msg),
        )

    def clear_context(self):
        self.engine.dialogue.refs.clear()
        self.engine.catalog.pending = None
        try:
            self.engine.chat.clear()
        except OSError:
            self.db.set("keep_dialog", False)
            self.error(
                "Контекст в памяти очищен. Проверьте права на conversation.dpapi."
            )

    def clear_chat(self):
        self.transcripts.stop()
        if self.microphone == "draft":
            self.hard_mute()
        self.turn += 1
        self.busy = False
        self.engine.partial = None
        self.live_span = None
        self.set_state("Ожидание")
        self.engine.cancel.set()
        self.voice.stop()
        self.dialog.clear()
        self.clear_context()
        self.reply.setText(self.greeting())

    def listening_caption(self, code):
        idle = (
            "Слушаю"
            if self.microphone == "once" or self.db.get("free", False)
            else "Ожидаю обращения"
        )
        message = {
            "WAKE_CANDIDATE": "Проверяю имя",
            "NAME": "Имя обнаружено",
            "WAIT": "Слушаю команду",
            "DIALOG": "Слушаю продолжение",
            "ASR": "Распознаю",
            "STT_FALLBACK": "Перепроверяю",
            "GIGA_CHECK": "Перепроверяю",
            "GIGA_PROPOSAL": "Требуется уточнение",
            "ACOUSTIC": "Требуется уточнение",
            "CLARIFY": "Требуется уточнение",
            "VERIFIED": "Обрабатываю",
            "MISSING": "Жду микрофон",
            "UNAVAILABLE": "Вход недоступен",
        }.get(code, idle)
        self.state_text.setText(message)

    def set_state(self, s):
        if s == "Ожидание":
            if self.engine.sleeping:
                s = "Сон"
            elif self.microphone != "off":
                s = "Слушаю"
        if s == self.core.state:
            # Starting the device and receiving its final mode both map to
            # listening. Only the latter tells us if this is a manual request.
            if s == "Слушаю":
                self.frame_rate()
            return
        self.core.envelope.reset()
        self.core.state = self.floating.state = s
        if s == "Слушаю" and self.microphone in ("once", "continuous"):
            self.listening_caption(
                "DIALOG" if self.voice.dialog_until > time.monotonic() else "INPUT"
            )
        else:
            self.state_text.setText(state_caption(s))
        self.bars.setVisible(self.stack.currentIndex() != 0 and s == "Ответ")
        self.frame_rate()

    @Slot(list)
    def levels(self, v):
        if self.core.anim and self.core.state == "Слушаю":
            self.core.envelope.feed(time.monotonic(), v)

    @Slot(int, float, list)
    def playback_levels(self, ticket, due, bars):
        if self.core.anim and self.core.state == "Ответ" and ticket == self.voice.epoch:
            self.core.envelope.feed(due, bars)

    def update_start_hint(self):
        paused = self.listen_start.isChecked() and self.db.get("hard_mute", False)
        self.start_hint.setText(
            "Фоновый запуск приостановлен. Чтобы разрешить его, нажмите «По имени в фоне» на главной."
            if paused
            else "Полное отключение микрофона сохраняется и после перезапуска. Для возобновления нажмите «По имени в фоне» на главной."
        )

    def toggle_background(self):
        if self.microphone == "continuous":
            self.hard_mute()
        elif self.microphone == "off":
            self.toggle_mic("continuous")
        else:
            self.error("Завершите текущую запись перед фоновым прослушиванием.")

    def allow_voice_change(self, option):
        """Don't change authorization rules while a capture can still deliver audio."""
        if self.microphone == "off":
            return True
        if self.microphone != "continuous" or self.pending_voice_preference:
            return False
        ticket = self.voice.cancel
        target = not option.isChecked()
        if self.confirm_voice_change(option, target) and (
            not self.quitting
            and self.microphone == "continuous"
            and ticket is self.voice.cancel
            and not ticket.is_set()
        ):
            self.pending_voice_preference = (option, target, ticket)
            self.hard_mute()
        return False

    def confirm_voice_change(self, option, target):
        action = "включить" if target else "выключить"
        dialog = QMessageBox(self)
        dialog.setWindowTitle("AKI • Голос")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(f"Остановить фон и {action} «{option.text()}»?")
        info = "После изменения включите «По имени в фоне» вручную."
        if option is self.any_voice and target:
            info = "Команды сможет давать любой рядом. Профиль сохранится. " + info
        dialog.setInformativeText(info)
        apply = dialog.addButton("Остановить и " + action, QMessageBox.AcceptRole)
        cancel = dialog.addButton("Отмена", QMessageBox.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is apply

    def set_any_voice(self, enabled):
        self.cancel_review()
        self.db.set("verify", not enabled)
        self.match_bar.reset()
        self.voice_step("ANY" if enabled else "OWNER")

    def voice_step(self, code):
        if code == "MIC_OFF":
            self.update_start_hint()
            self.dismiss_offer()
        if code not in diag.STEPS:
            return
        if code in (
            "ONCE",
            "CONTINUOUS",
            "PROBE",
            "WAKE_TEST",
            "ASR",
            "PROFILE",
            "NO_NAME",
            "WAIT",
            "SHORT",
        ):
            self.match_bar.setValue(0)
            self.match_bar.setFormat("Не проверялся")
        if code == self.last_voice_step:
            return
        self.last_voice_step = code
        if self.microphone in ("once", "continuous") and self.core.state == "Слушаю":
            self.listening_caption(code)
        self.voice_diagnostic.setText("Диагностика · " + diag.line(code))
        diag.trace(self.db, code)
        if code == "WAIT":
            self.notice.setText(diag.STEPS["WAIT"])
            self.notice.show()
            self.notice_timer.start(6000)
        elif self.notice.text() == diag.STEPS["WAIT"]:
            self.notice.hide()

    @Slot(str, object)
    def event_received(self, key, value):
        if key == "dialog_open":
            self.voice_step("DIALOG")
            QTimer.singleShot(value * 1000, self, self.expire_dialog)
        elif key == "voice_journal":
            self.refresh_events()
        elif key == "voice_step":
            self.voice_step(value)
        elif key == "error":
            if value.startswith("Синтез"):
                diag.trace(self.db, "TTS_FAIL")
            if value.startswith("Микрофон"):
                self.input_info.setText(value)
            self.error(value)
        elif key == "catalog":
            self.found(value)
        elif key == "input_level":
            self.input_meter.setValue(value)
        elif key == "input_check":
            self.input_info.setText(value)
        elif key == "mic_issue":
            self.voice_step(value.name)
            if self.input_issue != value:
                self.input_issue = value
                self.input_info.setText(value.hint)
                self.error(value.hint)
        elif key == "mic":
            if value != "off":
                if self.input_issue and self.notice.text() == self.input_issue.hint:
                    self.notice.hide()
                self.input_issue = None
            snapshot = (value, self.input_issue)
            if self.mic_snapshot == snapshot:
                return
            self.mic_snapshot = snapshot
            self.update_start_hint()
            previous, self.microphone = self.microphone, value
            if value in ("continuous", "once", "probe", "wake_test", "level", "enroll"):
                self.voice_step("INPUT")
            elif value == "off":
                if previous != "off":
                    diag.trace(self.db, "INPUT_END")
                if self.input_issue:
                    self.voice_step(self.input_issue.name)
                elif self.last_voice_step in (
                    "DENIED",
                    "MISSING",
                    "CHANGED",
                    "UNAVAILABLE",
                    "INPUT",
                    "WAIT",
                ):
                    self.voice_step("MIC_OFF")
            if value == "off" and getattr(self, "restart_input", False):
                self.restart_input = False
                QTimer.singleShot(100, self, self.resume_input)
            for option in self.guarded_voice_options:
                option.setEnabled(value in ("off", "continuous"))
            self.voice_lock_hint.setVisible(value != "off")
            self.voice_lock_hint.setText(
                "Фон включён. При смене режима доступа, GigaAM или обращения без имени "
                "AKI предложит остановить микрофон."
                if value == "continuous"
                else "Настройки доступа, GigaAM и обращения без имени доступны после остановки записи."
            )
            self.inputs.setEnabled(value in ("off", "continuous"))
            self.background_button.setEnabled(value in ("off", "continuous"))
            self.background_button.setText(
                "Отключить фон" if value == "continuous" else "По имени в фоне"
            )
            self.level_button.setEnabled(value == "off")
            self.probe_button.setEnabled(value == "off")
            self.wake_button.setEnabled(value == "off")
            self.discard_button.setEnabled(value == "off")
            self.remove_profile_button.setEnabled(value == "off")
            if value == "off" and self.probe_pending:
                self.probe_pending = False
                self.probe_info.setText(
                    "Проверка завершена без результата. Попробуйте ещё раз."
                )
            self.floating.mic = value
            self.floating.mic_issue = self.input_issue
            self.floating.update()
            off = value == "off"
            self.mic_status.setText(
                "●  "
                + (self.input_issue.title if self.input_issue else "Микрофон выключен")
                if off
                else "●  Подключаю микрофон"
                if value == "starting"
                else "●  Диктовка в черновик"
                if value == "draft"
                else "●  Проверка микрофона"
                if value == "level"
                else "●  Проверка имени"
                if value == "wake_test"
                else "●  Запись в WAV"
                if value == "record"
                else "●  Микрофон включён • "
                + ("свободно" if self.db.get("free", False) else "по имени")
                if value == "continuous"
                else "●  Микрофон включён"
            )
            if value in ("continuous", "once") and not self.db.get("verify", True):
                self.mic_status.setText(self.mic_status.text() + " • любой голос")
            self.mic_status.setStyleSheet("color:#b4a8bd" if off else "color:#eb96b2")
            self.mic_caption.setText(self.mic_status.text().lstrip("● "))
            self.mic_light.active = not off
            self.mic_light.update()
            self.mic_pill.setProperty("active", not off)
            for view in (self.mic_pill, *self.mic_pill.findChildren(QLabel)):
                view.style().unpolish(view)
                view.style().polish(view)
            self.mic_button.setText("Говорить" if off else "Отключить")
            if self.tray:
                self.tray_listen.setEnabled(off)
            if off and self.pending_voice_preference:
                option, target, ticket = self.pending_voice_preference
                self.pending_voice_preference = None
                if (
                    not self.quitting
                    and not self.input_issue
                    and ticket is self.voice.cancel
                    and ticket.is_set()
                ):
                    option.setChecked(target)
                    message = "Настройка сохранена. Для прослушивания нажмите «По имени в фоне»."
                    self.input_info.setText(message)
                    self.notice.setText(message)
                    self.notice.show()
                    self.notice_timer.start(6000)
            if self.tray:
                self.tray.setToolTip("AKI • " + self.mic_status.text())
                self.tray.setIcon(self.windowIcon() if off else icon(6, "#eb96b2", 48))
            if off:
                self.input_meter.setValue(0)
            if (
                not self.busy
                and not self.input_issue
                and self.core.state not in ("Синтез", "Ответ")
            ):
                self.set_state("Ожидание")
        elif key == "wake_result":
            ticket, stages, message = value
            if ticket is not self.voice.cancel or ticket.is_set() or self.quitting:
                return
            self.probe_pending = False
            for stage in stages:
                self.voice_step(stage)
            if self.stack.currentIndex() != 6:
                # The decoder can finish after the user has left the voice page.
                self.clear_wake_preview()
                return
            self.probe_info.setText(message + " Команда не выполнялась.")
            self.wake_preview_timer.start(30000)
        elif key == "probe":
            self.probe_pending = False
            self.probe_info.setText(value + " Команда не выполнялась.")
        elif key == "match":
            self.match_bar.setFormat("%p%")
            self.match_bar.setValue(max(0, value))
        elif key == "enroll":
            self.discard_button.setVisible(value < 3)
            self.sample_info.setText(
                "Профиль WeSpeaker сохранён."
                if value == 3
                else f"Принято образцов • {value} из 3. Следующая фраза — "
                + self.enrollment_hint(value)
            )
        elif key == "speech":
            if value in ("Синтез", "Ответ"):
                diag.trace(self.db, "TTS" if value == "Синтез" else "TTS_PLAY")
            # A stopped voice can finish after a new command has begun.
            if value != "Ожидание" or self.core.state in ("Синтез", "Ответ"):
                self.set_state(value)
        elif key == "state":
            self.set_state(value)

    def expire_dialog(self):
        if (
            self.last_voice_step == "DIALOG"
            and time.monotonic() >= self.voice.dialog_until
        ):
            self.voice_step(
                "CONTINUOUS" if self.microphone == "continuous" else "MIC_OFF"
            )

    def dismiss_offer(self):
        if self.voice_offer is not None:
            self.voice_offer.reject()

    def cancel_review(self):
        self.voice.stop()
        self.dismiss_offer()

    def offer_command(self, proposal, current, *, acoustic=False):
        if self.busy or self.voice_offer is not None:
            self.voice_step("BUSY")
            return
        self.restore()
        box = self.voice_offer = QMessageBox(self)
        box.setWindowTitle("Уточнение голосовой команды")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"Имеется в виду «{proposal.command}»?")
        seconds = 20
        box.setInformativeText(
            ("Проверьте обращение и команду. " if acoustic else "Вариант GigaAM v4. ")
            + f"Через {seconds} секунд предложение будет отменено."
        )
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        box.button(QMessageBox.Yes).setText("Передать AKI")
        box.button(QMessageBox.No).setText("Отменить")
        # A delayed event loop may handle the click before the timer event.
        expires = time.monotonic() + seconds

        def finished(answer):
            self.voice_offer = None
            box.deleteLater()
            if (
                answer == QMessageBox.Yes
                and time.monotonic() < expires
                and current()
                and not self.busy
                and not self.engine.sleeping
                and (acoustic or self.db.get("command_giga", False))
                and still_matches(self.engine, proposal)
            ):
                # Re-enter normal permission checks, including local confirmation.
                if self.submit(proposal.command, "voice") is not False:
                    self.recent_voice = (proposal.command, time.monotonic())

        box.finished.connect(finished)
        self.voice_step("ACOUSTIC" if acoustic else "GIGA_PROPOSAL")
        QTimer.singleShot(seconds * 1000, box, box.reject)
        box.open()

    def heard(self, mode, x, result):
        ticket = self.voice.cancel
        # Preserve the microphone worker's generation across the handoff.
        epoch = result.get("request_epoch", self.voice.epoch)
        input_lost = result.get("input_lost")
        addressed = personal = False

        def current():
            return (
                not self.quitting
                and ticket is self.voice.cancel
                and not ticket.is_set()
                and epoch == self.voice.epoch
                and not self.voice.input_lost.is_set()
                and (input_lost is None or not input_lost.is_set())
                and not self.db.get("hard_mute", False)
            )

        # A review is part of the original request. Only the explicit
        # confirmation dialog has a separate timeout once it is on screen.
        deadline = time.monotonic() + REQUEST_SECONDS
        deadline = min(deadline, result.get("request_deadline", deadline))

        def deliverable():
            if not current():
                return False
            if time.monotonic() >= deadline:
                self.bus.event.emit("voice_step", "ASR_TIMEOUT")
                return False
            return True

        def wait_for_command(*, confirm=False):
            # Resolving a wake can itself outlive the request budget.
            if not deliverable():
                return
            if confirm:
                result["confirm_next"] = True
            self.bus.event.emit("voice_step", "WAIT")
            return True

        def route(command, uncertain=False):
            def finish(proposal):
                if not deliverable():
                    return
                # Deduplicate at dispatch. A queued result invalidated by a
                # stop, timeout or reconnect must not shadow a fresh wake.
                now = time.monotonic()
                if (
                    mode == "continuous"
                    and self.recent_voice[0] == command
                    and now - self.recent_voice[1] < 2
                ):
                    self.voice_step("DUPLICATE")
                    return
                if proposal and not self.engine.sleeping:
                    self.offer_command(proposal, current)
                elif uncertain:
                    self.voice_step("UNCLEAR")
                    self.error(diag.STEPS["UNCLEAR"])
                elif self.submit(command, "voice") is not False:
                    self.recent_voice = (command, now)

            if (
                not addressed
                or personal
                or x is None
                or result.get("backend") == "giga"
                or self.engine.sleeping
                or not self.db.get("command_giga", False)
            ):
                self.bus.post.emit(lambda: finish(None))
                return

            def step(code):
                if current():
                    self.bus.event.emit("voice_step", code)

            def read():
                if not current():
                    raise InterruptedError()
                text = self.voice.pool.dictate(x, cancel=ticket, blocking=False)
                if text is None:
                    step("BUSY")
                    return ""
                return text

            def check():
                try:
                    if time.monotonic() >= deadline:
                        return None
                    return review(
                        self.engine,
                        command,
                        uncertain=uncertain,
                        named=named,
                        read=read,
                        step=step,
                    )
                except InterruptedError:
                    return None
                except Exception:
                    step("GIGA_FAIL")
                    return None

            self.job(check, finish, native=True)

        def journal(state):
            if (
                addressed
                and not result.get("confirm_only")
                and current()
                and log_command(self.db, result.get("text", ""), state)
            ):
                self.bus.event.emit("voice_journal", None)

        try:
            if mode == "draft":
                # Dictation has its own non-executing destination. Never pass
                # the transcript to the router, even if it sounds imperative.
                if self.db.get("verify", True):
                    self.profile.verify_speaker(
                        result, lambda score: self.bus.event.emit("match", score)
                    )
                self.bus.post.emit(lambda: self.transcripts.from_mic(x, result, ticket))
                return
            if mode == "wake_test":
                if not ticket.is_set():
                    stages, message = self.profile.test_name(x, result)
                    self.bus.event.emit("wake_result", (ticket, stages, message))
                return
            if mode == "probe":
                report = self.profile.probe(
                    x,
                    result,
                    lambda score: self.bus.event.emit("match", score),
                    step=lambda code: self.bus.event.emit("voice_step", code),
                )
                self.bus.event.emit("probe", report)
                return
            if mode == "enroll":
                return self.bus.event.emit("enroll", self.profile.enroll(x, result))
            if not deliverable():
                return
            text = self.profile.wake_text(result)
            if result.get("only_wake") and not WAKE.fullmatch(text):
                from .speech.wake import confusable

                if (
                    result.get("acoustic_wake")
                    and mode in ("continuous", "once")
                    and not self.engine.sleeping
                    and not confusable(text)
                ):
                    return wait_for_command(confirm=True)
                return
            if mode == "dialog":
                if not self.db.get("verify", True) or self.engine.sleeping:
                    return
                mode = "followup"
            if (
                mode == "continuous"
                and result.get("acoustic_wake")
                and not WAKE.match(text)
                and not self.engine.sleeping
            ):
                from .speech.recognition import rescue

                candidate = rescue(text)
                if candidate is not None:
                    if not candidate:
                        return wait_for_command(confirm=True)
                    result["confirm_only"] = True
                    text = candidate
                    result = dict(result, text=text)
                    mode = "followup"
            if not text:
                self.bus.event.emit("voice_step", "ASR_EMPTY")
                if mode != "continuous":
                    self.bus.event.emit("error", diag.STEPS["ASR_EMPTY"])
                return
            if WAKE.fullmatch(text) and mode in ("once", "continuous"):
                if not self.profile.confident(result):
                    raise VoiceError("UNCLEAR", diag.STEPS["UNCLEAR"])
                return wait_for_command(confirm=result.get("confirm_only"))
            named = bool(WAKE.match(text))
            # Do not transcribe arbitrary room speech in free mode. A wake alone
            # is not a command. Log only after the owner gate (when enabled).
            addressed = mode in ("once", "followup") or (mode == "continuous" and named)
            if named:
                self.bus.event.emit("voice_step", "NAME")
            # During sleep only an explicit wake command is allowed. A valid
            # follow-up inherits the name, never a previous speaker decision.
            request = result
            if mode == "followup" and self.engine.sleeping and not named:
                request = dict(result, text="аки " + text)
            cmd = self.profile.authorize(
                request,
                mode in ("once", "interrupt", "followup"),
                self.engine.sleeping,
                lambda v: self.bus.event.emit("match", v),
                require_owner=mode == "followup" and self.db.get("verify", True),
            )
            if not deliverable():
                return
            if cmd:
                if request.get("guest"):

                    def guest_reply():
                        if deliverable() and not self.engine.sleeping:
                            self.voice_step("GUEST")
                            self.write_answer(
                                self.engine.quick_reply(cmd, "voice"), True
                            )

                    self.bus.post.emit(guest_reply)
                    return
                self.bus.event.emit(
                    "voice_step", "VERIFIED" if self.db.get("verify", True) else "ANY"
                )
                if mode == "interrupt":
                    # Stop playback immediately after verification. A queued
                    # stop would also invalidate the next utterance.
                    if current() and clean(cmd).replace(",", "") in (
                        "замолчи",
                        "стоп",
                        "подожди",
                        "нет я имел в виду другое",
                    ):
                        self.voice.stop()
                    return
                if result.get("confirm_only"):
                    if (
                        plain(cmd)
                        and len(self.engine.split_sequence(cmd, "voice")) == 1
                    ):
                        skill, _ = self.engine.match(cmd)
                        if skill and skill.level < 3:
                            offer = Proposal(cmd, skill.name)
                            self.bus.post.emit(
                                lambda: (
                                    self.offer_command(offer, current, acoustic=True)
                                    if deliverable()
                                    else None
                                )
                            )
                            return
                    self.bus.event.emit("voice_step", "CLARIFY")
                    return
                if clean(cmd) in (
                    "заверши диалог",
                    "конец диалога",
                    "закончи разговор",
                ):
                    self.voice.stop()
                    self.engine.music_until = 0
                    self.bus.event.emit("voice_step", "CONTINUOUS")
                    return
                if mode in ("once", "continuous", "followup"):
                    from .speech.corrections import resolve

                    personal = bool(resolve(self.db, self.engine._request(cmd)))
                    if not personal:
                        cmd = result.get("discord_command") or cmd
                journal("manual" if mode == "once" else "command")
                route(cmd)
            else:
                self.bus.event.emit(
                    "voice_step", "SLEEP" if self.engine.sleeping else "NO_NAME"
                )
        except VoiceError as e:
            if e.code == "UNCLEAR":
                if addressed and not deliverable():
                    return
                if result.get("confirm_only"):
                    self.bus.event.emit("voice_step", "CLARIFY")
                    return
                journal("confidence")
                # Only authorize() can reach this branch with addressed=True,
                # after the existing owner gate. An isolated wake never qualifies.
                if addressed and self.db.get("command_giga", False):
                    self.bus.event.emit(
                        "voice_step",
                        "VERIFIED" if self.db.get("verify", True) else "ANY",
                    )
                    route(activate(text, True), uncertain=True)
                    return
            self.bus.event.emit("voice_step", e.code)
            self.bus.event.emit("error", str(e))
        except Exception as e:
            self.bus.event.emit("voice_step", "ASR_FAIL")
            self.bus.event.emit("error", str(e))

    def hard_mute(self):
        self.db.set("hard_mute", True)
        self.bus.event.emit("voice_step", "MIC_OFF")
        self.voice.mute()
        if self.speech_tool is not None and getattr(self.speech_tool, "busy", False):
            self.speech_tool.reject()

    def enrollment_hint(self, index=0):
        return (
            "«Подскажи, пожалуйста, сколько сейчас времени и какая сегодня погода».",
            "«Сегодня я настраиваю персональный голосовой помощник на своём компьютере».",
            "«Расскажи мне, пожалуйста, какие задачи мне нужно выполнить сегодня утром».",
        )[index]

    def speech_dialog(self, tool, tab=0):
        """Keep setup, calibration, drafts and voice commands mutually exclusive."""
        from .model_ui import _busy

        if self.speech_tool is not None:
            return
        if message := _busy(self, GIGA):
            return self.error(message)
        if self.voice.playing.is_set() or (
            self.voice.capture and self.voice.capture.is_alive()
        ):
            return self.error("Сначала остановите прослушивание и озвучку.")
        if tool == "whisper":
            from .speech.whisper_ui import WhisperDialog

            dialog = WhisperDialog(self)
        elif tool == "dictionary":
            from .speech.dictionary_ui import DictionaryDialog

            dialog = DictionaryDialog(self)
        elif tool == "users":
            from .speech.users_ui import UsersDialog

            dialog = UsersDialog(self)
        else:
            from .speech.lab_ui import LabDialog

            # The lab benchmarks the selected hardware. Drop any temporary
            # fullscreen limits left by the last live request.
            self.voice.pool.limited = False
            dialog = LabDialog(self)
            dialog.tabs.setCurrentIndex(tab)
        self.speech_tool = dialog
        try:
            dialog.exec()
        finally:
            # Application exit can unwind the nested event loop without
            # calling reject(). Cancel before releasing the active dialog.
            if getattr(dialog, "busy", False):
                dialog.cancel.set()
                self.voice.pool.cancel()
            self.speech_tool = None
            delay = self.db.get("command_pause_ms")
            if type(delay) is int and 450 <= delay <= 1500:
                blocked = self.command_pause.blockSignals(True)
                self.command_pause.setValue(delay)
                self.command_pause.blockSignals(blocked)

    def toggle_mic(self, mode="once"):
        if self.speech_tool is not None:
            return self.error("Сначала закройте окно настройки голоса.")
        if (
            self.removing_model in MIC_MODELS or self.removing_model == "Whisper"
        ) and self.microphone == "off":
            return self.error("Дождитесь окончания удаления голосовой модели.")
        if self.transcripts.mic_ticket is not None:
            return self.error("Дождитесь черновика или нажмите «Стоп» для отмены.")
        if (
            self.microphone != "off"
            or self.voice.capture
            and self.voice.capture.is_alive()
        ):
            self.hard_mute()
            return
        self.voice_step(mode.upper())
        if mode == "level":
            self.input_info.setText(
                "Скажите несколько слов. Проверяю сигнал 4 секунды, без записи и распознавания."
            )
            self.input_meter.setValue(0)
            self.event_received("mic", "starting")
            try:
                self.voice.start(mode)
            except Exception as exc:
                self.event_received("mic", "off")
                self.error(str(exc))
            return
        denied = audio_status.denied()
        if denied or self.inputs.currentText().startswith("Недоступно"):
            issue = Issue.DENIED if denied else Issue.CHANGED
            self.event_received("mic_issue", issue)
            self.event_received("mic", "off")
            return
        try:
            required = (
                "Речь RU" if self.voice.primary(mode) == "vosk" else None,
                self.voice.speaker_model(mode),
                "Silero VAD",
            )
        except ValueError as e:
            self.voice_step("PROFILE")
            self.navigate(6)
            return self.error(str(e))
        missing = [k for k in required if k and not valid(self.voice.root, k)]
        if missing:
            self.voice_step("PACK")
            self.navigate(9)
            return self.error("Нужны модели для микрофона • " + ", ".join(missing))
        if (
            mode not in ("enroll", "wake_test")
            and (mode == "probe" or self.db.get("verify", True))
            and not self.profile.path.is_file()
        ):
            self.voice_step("PROFILE")
            self.navigate(6)
            self.stack.widget(6).ensureWidgetVisible(self.sample_info)
            return self.error("Для голосовых команд запишите три образца.")
        if mode not in ("probe", "enroll", "wake_test"):
            self.db.set("hard_mute", False)
        if mode in ("probe", "wake_test"):
            self.wake_preview_timer.stop()
            self.probe_pending = True
            self.match_bar.setValue(0)
            self.probe_info.setText(
                "Скажите «Аки, который час?». Текст виден только здесь 30 секунд."
                if mode == "wake_test"
                else "Скажите «Аки, скажи сколько сейчас времени». Проверка без выполнения."
            )
        self.event_received("mic", "starting")
        try:
            self.voice.start(mode)
        except Exception as e:
            self.event_received("mic", "off")
            self.error(str(e))

    def toggle_widget(self):
        self.floating.setVisible(not self.floating.isVisible())

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("AKI")
        self.menu = QMenu(self)
        self.menu.addAction("Открыть", self.restore)
        self.menu.addAction("Виджет", self.toggle_widget)
        self.tray_listen = self.menu.addAction("Слушать в фоне", self.toggle_background)
        self.menu.addAction("Остановить микрофон", self.hard_mute)
        self.menu.addAction("Выйти", self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda why: self.restore() if why == QSystemTrayIcon.Trigger else None
        )
        self.tray.show()

    def quit(self):
        if self.quitting:
            return
        if self.speech_tool is not None:
            self.speech_tool.reject()
            if self.speech_tool is not None and self.speech_tool.isVisible():
                QTimer.singleShot(200, self, self.quit)
                return
        self.quitting = True
        self.transcripts.stop()
        self.capture_timer.stop()
        self.allow_capture()
        self.engine.cancel.set()
        for timer in (self.timer, self.notice_timer, self.error_timer):
            timer.stop()
        for win, key in ((self, "window_geometry"), (self.floating, "widget_geometry")):
            self.db.set(key, bytes(win.saveGeometry().toBase64()).decode())
        self.voice.stop()
        self.voice.mute()
        self.floating.close()
        if self.tray:
            self.tray.hide()
        if getattr(self, "mobile", None):
            self.mobile.stop()
        if getattr(self, "keys", None):
            self.keys.stop()
        QApplication.quit()

    def closeEvent(self, event):
        if self.tray and not self.quitting and self.db.get("tray", True):
            event.ignore()
            self.hide()
        else:
            event.accept()
            self.quit()

    def pref(self, idx, title, key, default, options=None, after=None):
        def save(value):
            self.db.set(key, value)
            if after:
                after()

        value = self.db.get(key, default)
        if isinstance(default, bool):
            w = PreferenceSwitch(title)
            w.setProperty("setting", key)
            w.setChecked(value)
            w.toggled.connect(save)
            self.pages[idx].addWidget(w)
            return w
        if isinstance(default, int):
            w = QSpinBox()
            w.setRange(*options)
            w.setValue(value)
            w.valueChanged.connect(save)
        elif options:
            w = QComboBox()
            if isinstance(options, dict):
                for identifier, caption in options.items():
                    w.addItem(caption, identifier)
                w.setCurrentIndex(max(0, w.findData(value)))
                w.currentIndexChanged.connect(lambda _: save(w.currentData()))
            else:
                w.addItems(options)
                w.setCurrentText(value)
                w.currentTextChanged.connect(save)
        else:
            w = QLineEdit(value)
            w.setMaxLength(320)

            def commit():
                text = w.text().strip()
                if SECRET.search(text):
                    w.setText(self.db.get(key, default))
                    self.error("Не сохраняю возможный секрет.")
                else:
                    save(text or default)

            w.editingFinished.connect(commit)
        self.pages[idx].addWidget(row(label(title, wrap=idx == 9), None, w))
        return w

    def commands_page(self):
        l = self.pages[2]
        self.command_filter = QLineEdit()
        self.command_filter.setPlaceholderText(
            "Поиск по командам • вкладка, монитор, звук…"
        )
        self.command_filter.setClearButtonEnabled(True)
        self.command_filter.textChanged.connect(self.filter_commands)
        l.addWidget(self.command_filter)
        self.commands = QListWidget()
        self.commands.setMinimumHeight(200)
        l.addWidget(label("Двойной щелчок переносит пример в поле ввода.", "muted"))
        self.commands.itemDoubleClicked.connect(
            lambda item: (self.navigate(0), self.entry.setText(item.text()))
        )
        l.addWidget(self.commands)
        l.addWidget(label("РАЗРЕШЁННЫЕ ПРИЛОЖЕНИЯ И САЙТЫ", "tag"))
        self.installed = QComboBox()
        self.installed.setMaximumWidth(360)
        l.addWidget(
            row(
                self.installed,
                button(
                    "Разрешить",
                    lambda: self.alias("apps", self.installed.currentData()),
                ),
                button("Выбрать EXE", self.pick_app),
                button("Сайт", self.bookmark),
                None,
            )
        )
        self.links = QListWidget()
        l.addWidget(self.links)
        from .mail import configure

        l.addWidget(
            row(
                button(
                    "Обновить список",
                    lambda: self.job(self.engine.catalog.refresh, self.found),
                ),
                button("Убрать разрешение", self.unlink),
                None,
                button("Настроить почту", lambda: configure(self)),
            )
        )

    def filter_commands(self, text):
        tokens = clean(text).split()
        for index in range(self.commands.count()):
            item = self.commands.item(index)
            example = clean(item.text())
            item.setHidden(not all(token in example for token in tokens))

    def found(self, data):
        self.installed.clear()
        for name, path in sorted(data.items()):
            self.installed.addItem(name, path)

    def pick_app(self):
        path = QFileDialog.getOpenFileName(
            self, "Программа", "", "Программы (*.exe *.lnk)"
        )[0]
        if path:
            self.alias("apps", path)

    def bookmark(self):
        url, ok = QInputDialog.getText(self, "Закладка", "Адрес HTTPS")
        if ok:
            try:
                self.alias("sites", safe_url(url))
            except ValueError as e:
                self.error(str(e))

    def alias(self, key, path):
        if not path:
            return self.error("Сначала выберите приложение.")
        name, ok = QInputDialog.getText(
            self,
            "Разрешить запуск, в том числе с телефона",
            str(path) + "\nПсевдоним",
            text=self.installed.currentText()
            if path.startswith("shell:AppsFolder")
            else Path(path).stem.lower()
            if key == "apps"
            else "",
        )
        if (
            ok
            and clean(name)
            and not SECRET.search(name)
            and (key == "apps" or not SECRET.search(path))
        ):
            self.db.set(key, self.db.get(key, {}) | {clean(name): path})
            self.refresh()

    def unlink(self):
        if item := self.links.currentItem():
            k, n = item.data(Qt.UserRole)
            data = self.db.get(k, {})
            data.pop(n, None)
            self.db.set(k, data)
            self.refresh()

    def memory_page(self):
        l = self.pages[4]
        self.kind = QComboBox()
        for t, k in [
            ("Предпочтения", "memory"),
            ("Заметки", "note"),
            ("Задачи", "task"),
            ("Выполненные задачи", "done"),
            ("Напоминания", "alarm"),
        ]:
            self.kind.addItem(t, k)
        self.kind.currentIndexChanged.connect(lambda: self.refresh())
        self.records = QListWidget()
        self.records.setMinimumHeight(260)
        self.records.setWordWrap(True)
        l.addWidget(self.kind)
        l.addWidget(self.records)
        self.finish_task = button("Готово", self.task_toggle)
        l.addWidget(
            row(
                button("Добавить", lambda: self.edit_record(True), "action"),
                button("Изменить", lambda: self.edit_record(False)),
                self.finish_task,
                button("Удалить", self.delete_record),
                None,
            )
        )
        self.trace_list = QListWidget()
        self.trace_list.setMinimumHeight(200)
        self.trace_list.setWordWrap(True)
        self.trace_rows = []
        self.pages[12].addWidget(
            row(
                label("Диагностика", "tag"),
                None,
                button("Сохранить диагностику…", self.export_diagnostics, "action"),
            )
        )
        self.export_info = label(
            "До 500 шагов, режимы голоса и наличие моделей. Без фраз, звука, профиля, путей и имён устройств.",
            "muted",
            True,
        )
        self.pages[12].addWidget(self.export_info)
        self.pages[12].addWidget(self.trace_list)
        self.pages[12].addWidget(label("События", "tag"))
        self.events = QListWidget()
        self.events.setMinimumHeight(180)
        self.pages[12].addWidget(self.events)
        self.export_speech = button("Сохранить фразы…", self.export_phrases)
        self.export_speech.setToolTip(
            "В отдельный TXT попадут только отмеченные строки «Речь»"
        )
        self.pages[12].addWidget(
            row(
                button("Копировать строку", self.copy_event),
                self.export_speech,
                button("Очистить журнал", lambda: self.clear_kind("event")),
                None,
            )
        )

    def copy_event(self):
        item = self.events.currentItem()
        if item:
            QApplication.clipboard().setText(item.text())
        else:
            self.error("Выберите строку журнала.")

    def refresh_events(self):
        self.events.clear()
        self.events.addItems(
            [f"{t}   {body}" for _, body, _, t in self.db.rows("event")]
        )

    def refresh_diagnostics(self):
        rows = list(diag.lines(self.db))
        if rows != self.trace_rows:
            self.trace_rows = rows
            self.trace_list.clear()
            self.trace_list.addItems(rows)

    def export_phrases(self):
        entries = phrase_rows(self.db)
        if not entries:
            return self.error(
                "Нет доступных строк «Речь». В «Голосе» с согласия говорящего включите "
                "запись текста обращений, затем нажмите «Говорить» и повторите команду."
            )
        dialog = QDialog(self)
        dialog.setWindowTitle("AKI • Выберите фразы")
        dialog.resize(670, 430)
        layout = QVBoxLayout(dialog)
        layout.addWidget(
            label(
                "Отметьте только фразы, которыми говорящий согласился поделиться. "
                "Проверьте их на личные данные. Отдельный TXT сохранится на этом ПК.",
                "muted",
                True,
            )
        )
        choices = QListWidget(dialog)
        choices.setWordWrap(True)
        layout.addWidget(choices)
        for key, line in entries.items():
            item = QListWidgetItem(line, choices)
            item.setData(Qt.UserRole, key)
            item.setCheckState(Qt.Unchecked)
        confirm = button("Сохранить выбранное…", dialog.accept, "action")
        confirm.setEnabled(False)

        def selected():
            for index in range(choices.count()):
                item = choices.item(index)
                if item.checkState() == Qt.Checked:
                    yield item.data(Qt.UserRole)

        choices.itemChanged.connect(lambda: confirm.setEnabled(any(selected())))
        layout.addWidget(row(None, button("Отмена", dialog.reject), confirm))
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            keys = list(selected())
        finally:
            dialog.deleteLater()
        if keys:
            self.save_report(keys, entries)

    def export_diagnostics(self):
        self.save_report()

    def save_report(self, keys=(), entries=None):
        stem = "AKI-phrases" if keys else "AKI-diagnostics"
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить выбранные фразы" if keys else "Сохранить диагностику",
            datetime.now().strftime(stem + "-%Y%m%d-%H%M%S.txt"),
            "Текстовый файл (*.txt)",
        )
        if not target:
            return
        path = Path(target)
        if path.suffix.lower() != ".txt":
            path = path.with_name(path.name + ".txt")
        if keys:
            current = phrase_rows(self.db)
            if any(current.get(k) != entries[k] for k in keys):
                return self.error("Журнал изменился. Выберите фразы ещё раз.")
            content = "\n".join(current[k] for k in reversed(keys)) + "\n"
        else:
            content = diag.report(self.db)
        try:
            with path.open("x", encoding="utf-8-sig") as file:
                file.write(content)
        except FileExistsError:
            return self.error("Такой файл уже есть. Выберите другое имя.")
        except OSError:
            return self.error("Не удалось сохранить TXT. Выберите доступную папку.")
        self.export_info.setText(
            "Выбранные фразы сохранены отдельно. Проверьте TXT перед отправкой."
            if keys
            else "Диагностика сохранена. Файл можно открыть и проверить перед отправкой."
        )

    def clear_kind(self, k):
        if (
            QMessageBox.question(
                self,
                "AKI",
                "Удалить записи?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            self.db.remove(k)
            if k == "event":
                self.db.remove("diagnostic")
                self.refresh_diagnostics()
            self.refresh()

    def edit_record(self, new):
        kind = self.kind.currentData()
        item = self.records.currentItem()
        if not new and not item:
            return
        original = "" if new else item.data(Qt.UserRole + 1)
        number = None if new else item.data(Qt.UserRole)
        due = None
        if kind == "alarm":
            from .planning import edit_appointment

            result = edit_appointment(
                self, original, None if new else item.data(Qt.UserRole + 2)
            )
            if not result:
                return
            body, due = result
        else:
            body, ok = QInputDialog.getMultiLineText(self, "AKI", "Текст", original)
            if not ok or not body.strip():
                return
        try:
            if not new:
                self.db.edit(kind, number, body, due)
                if kind == "memory":
                    self.clear_context()
                if kind == "alarm":
                    self.warned.discard(number)
            else:
                self.db.add(kind, body, due)
            self.refresh()
        except ValueError as e:
            self.error(str(e))

    def task_toggle(self):
        item = self.records.currentItem()
        if not item:
            return self.error("Выберите задачу.")
        try:
            self.db.set_task_done(
                item.data(Qt.UserRole), self.kind.currentData() == "task"
            )
            self.refresh()
        except ValueError as ex:
            self.error(str(ex))

    def delete_record(self):
        if item := self.records.currentItem():
            self.db.remove(self.kind.currentData(), item.data(Qt.UserRole))
            if self.kind.currentData() == "memory":
                self.clear_context()
            self.refresh()

    def refresh(self):
        self.owner.setText(self.db.get("owner", "Палач"))
        self.keep_dialog.blockSignals(True)
        self.keep_dialog.setChecked(self.db.get("keep_dialog", False))
        self.keep_dialog.blockSignals(False)
        self.quiet_box.setChecked(self.db.get("quiet", False))
        self.mode.setCurrentText(self.db.get("mode", MODES[1]))
        self.commands.clear()
        self.commands.addItems([s.example for s in self.engine.skills.values()])
        self.filter_commands(self.command_filter.text())
        if self.stack.currentIndex() == 12:
            self.refresh_diagnostics()
        self.refresh_events()
        self.records.clear()
        self.finish_task.setVisible(self.kind.currentData() in ("task", "done"))
        self.finish_task.setText(
            "Выполнено" if self.kind.currentData() == "task" else "Вернуть"
        )
        items = self.db.rows(self.kind.currentData())
        if self.kind.currentData() == "alarm":
            items.sort(key=lambda x: x[2])
        for i, body, due, t in items:
            self.records.addItem(
                (
                    datetime.fromtimestamp(due).strftime("%d.%m %H:%M") + "  "
                    if due
                    else ""
                )
                + body
            )
            item = self.records.item(self.records.count() - 1)
            item.setData(Qt.UserRole, i)
            item.setData(Qt.UserRole + 1, body)
            item.setData(Qt.UserRole + 2, due)
        self.links.clear()
        for k in ("apps", "sites"):
            for n, path in self.db.get(k, {}).items():
                self.links.addItem(n + "   •   " + path)
                self.links.item(self.links.count() - 1).setData(Qt.UserRole, (k, n))
        self.animations()

    def settings_pages(self):
        self.pref(5, "Обращение", "owner", "Палач", after=self.refresh)
        self.pref(5, "Личность", "role", ROLES[0], ROLES)
        self.pref(5, "Свой стиль для ИИ", "custom", "Отвечай спокойно и по делу.")
        self.pref(
            5,
            "Подробность ответов ИИ",
            "detail",
            "Обычно",
            ["Кратко", "Обычно", "Подробно"],
        )
        l = self.pages[6]
        l.addWidget(label("ГОЛОСОВОЕ УПРАВЛЕНИЕ", "tag"))
        self.input_info = label(
            "Выберите микрофон или используйте устройство Windows по умолчанию.",
            "muted",
            True,
        )
        self.input_meter = QProgressBar()
        self.input_meter.setRange(0, 100)
        self.input_meter.setValue(0)
        self.input_meter.setFormat("Сигнал   %p%")
        self.level_button = button(
            "Проверить микрофон · 4 с", lambda: self.toggle_mic("level"), "chip"
        )
        self.last_voice_step = "MIC_OFF"
        self.voice_diagnostic = label(
            "Диагностика · " + diag.line("MIC_OFF"), "muted", True
        )
        l.addWidget(self.voice_diagnostic)
        self.voice_center = button(
            "Настроить голос", lambda: self.speech_dialog("lab"), "action"
        )
        self.calibration_button = button(
            "Калибровка", lambda: self.speech_dialog("lab", 3), "chip"
        )
        self.lab_button = button(
            "Проверить речь", lambda: self.speech_dialog("lab", 2), "chip"
        )
        l.addWidget(
            row(self.voice_center, self.calibration_button, self.lab_button, None)
        )
        l.addWidget(
            row(
                button(
                    "Словарь исправлений",
                    lambda: self.speech_dialog("dictionary"),
                    "chip",
                ),
                button(
                    "Дополнительные голоса", lambda: self.speech_dialog("users"), "chip"
                ),
                None,
            )
        )
        l.addWidget(
            row(
                button(
                    "Копировать диагностику",
                    lambda: QApplication.clipboard().setText(
                        self.voice_diagnostic.text()
                    ),
                    "chip",
                ),
                None,
            )
        )
        self.voice_lock_hint = label("", "muted", True)
        self.voice_lock_hint.hide()
        l.addWidget(self.voice_lock_hint)
        self.any_voice = PreferenceSwitch("Принимать команды от любого голоса")
        self.any_voice.setProperty("setting", "verify")
        self.any_voice.setChecked(not self.db.get("verify", True))
        self.any_voice.toggled.connect(self.set_any_voice)
        l.addWidget(self.any_voice)
        l.addWidget(
            label(
                "При включении проверка владельца отключена. Команду может произнести кто угодно. Профиль сохраняется. Во время фонового прослушивания AKI запросит подтверждение остановки.",
                "muted",
                True,
            )
        )
        self.command_giga = self.pref(
            6,
            "Перепроверять неясные команды через GigaAM v4",
            "command_giga",
            False,
            after=self.cancel_review,
        )
        l.addWidget(
            label(
                "Установите GigaAM v4 в «Моделях ИИ». Используется при другом основном движке. "
                "Если основной движок другой, AKI может предложить вариант GigaAM на ПК.",
                "muted",
                True,
            )
        )
        self.listen_start = self.pref(
            6,
            "Слушать в фоне при запуске AKI",
            "listen_start",
            False,
            after=self.update_start_hint,
        )
        self.start_hint = label("", "muted", True)
        l.addWidget(self.start_hint)
        self.update_start_hint()
        self.voice_log = self.pref(
            6,
            "Записывать текст обращений в журнал событий на этом ПК",
            "voice_log",
            False,
        )
        l.addWidget(
            label(
                "Включайте с согласия говорящего. Журнал хранит распознанные команды без аудио. Фильтр может пропустить личные сведения. Проверяйте строки перед отправкой.",
                "muted",
                True,
            )
        )
        l.addWidget(label("УСТРОЙСТВА", "tag"))
        l.addWidget(self.input_info)
        self.inputs = QComboBox()
        self.outputs = QComboBox()
        for combo, title, key in (
            (self.inputs, "Микрофон", "input"),
            (self.outputs, "Вывод Silero", "output"),
        ):
            combo.addItem("По умолчанию", None)
            combo.setMinimumWidth(250)
            combo.setMaximumWidth(430)
            combo.currentIndexChanged.connect(
                lambda _, c=combo, k=key: self.choose_device(c, k)
            )
            l.addWidget(row(label(title), None, combo))
        l.addWidget(row(self.level_button, self.input_meter))
        if os.name == "nt":
            l.addWidget(
                row(
                    button(
                        "Доступ к микрофону Windows",
                        lambda: self.open_setting("privacy-microphone"),
                        "chip",
                    ),
                    button("Звук Windows", lambda: self.open_setting("sound"), "chip"),
                    None,
                )
            )
        l.addWidget(
            row(
                button(
                    "Обновить устройства",
                    self.refresh_audio,
                ),
                button("По имени в фоне / стоп", self.toggle_background),
                None,
            )
        )
        self.free_voice = self.pref(
            6, "Свободное обращение без имени в режиме прослушивания", "free", False
        )
        self.pref(
            6, "Принимать «окей» за «Аки» (больше ложных срабатываний)", "okay", False
        )
        self.guarded_voice_options = (
            self.any_voice,
            self.command_giga,
            self.free_voice,
        )
        for option in self.guarded_voice_options:
            option.before_toggle = self.allow_voice_change
        self.pref(6, "Порог совпадения, %", "threshold", DEFAULT_THRESHOLD, (30, 95))
        from .voice import DEFAULT_PAUSE_MS

        pause = self.pref(
            6,
            "Пауза до конца команды, мс",
            "command_pause_ms",
            DEFAULT_PAUSE_MS,
            (450, 1500),
        )
        self.command_pause = pause
        pause.setSingleStep(50)
        pause.setToolTip(
            "Применяется при следующем включении микрофона. При длинных паузах увеличьте значение и проверьте голос."
        )
        self.match_bar = QProgressBar()
        self.match_bar.setValue(0)
        self.match_bar.setFormat("Не проверялся")
        l.addWidget(row(label("Совпадение голоса"), self.match_bar))
        try:
            if self.profile.legacy():
                status = "Профиль Vosk. Для перехода на WeSpeaker установите «Диктор» и запишите три новых образца."
            elif self.profile.path.exists():
                status = "Профиль WeSpeaker сохранён."
            else:
                status = (
                    "Нужно три образца по 4–7 секунд. Первая фраза — "
                    + self.enrollment_hint()
                )
        except ValueError as e:
            status = str(e)
        self.sample_info = label(status, "muted", True)
        l.addWidget(self.sample_info)
        self.discard_button = button(
            "Отменить регистрацию", self.discard_enrollment, "chip"
        )
        self.discard_button.setToolTip(
            "Забыть новые образцы и оставить сохранённый профиль"
        )
        self.discard_button.hide()
        self.remove_profile_button = button(
            "Удалить профиль", self.reset_profile, "chip"
        )
        self.probe_button = button("Проверить голос", lambda: self.toggle_mic("probe"))
        self.probe_button.setToolTip(
            "Проверить одну фразу без выполнения команды и сохранения текста"
        )
        self.wake_button = button("Проверить имя", lambda: self.toggle_mic("wake_test"))
        self.wake_button.setToolTip(
            "Проверить «Аки» без профиля. Одна фраза на экране 30 секунд, без записи и выполнения."
        )
        self.wake_preview_timer = QTimer(self)
        self.wake_preview_timer.setSingleShot(True)
        self.wake_preview_timer.timeout.connect(self.clear_wake_preview)
        self.probe_info = label(
            "«Проверить имя» показывает одну фразу на 30 секунд без записи и выполнения. "
            "«Проверить голос» дополнительно сверяет профиль.",
            "muted",
            True,
        )
        l.addWidget(
            row(
                button("Записать образец", lambda: self.toggle_mic("enroll"), "action"),
                self.wake_button,
                self.probe_button,
                None,
            )
        )
        l.addWidget(self.probe_info)
        l.addWidget(row(self.discard_button, None, self.remove_profile_button))
        l.addWidget(label("СИНТЕЗ", "tag"))
        self.speak_option = self.pref(
            6, "Озвучивать ответы", "speak", self.voice.has_builtin()
        )
        self.speaker_choice = self.pref(
            6,
            "Голос",
            "speaker",
            "baya",
            {
                "baya": "Baya · встроенный"
                if self.voice.has_builtin()
                else "Baya · женский",
                "aidar": "Aidar · мужской",
                "kseniya": "Kseniya · женский",
                "xenia": "Xenia · женский",
                "eugene": "Eugene · мужской",
                "Windows": "Windows SAPI",
            },
        )
        self.pref(6, "Скорость, %", "speed", 100, (60, 160))
        self.pref(6, "Громкость, %", "gain", 80, (0, 100))
        self.pref(6, "Пауза Silero, мс", "pause", 150, (0, 1500))
        l.addWidget(
            row(
                button(
                    "Послушать",
                    lambda: self.voice.speak(self.greeting() + " Системы готовы."),
                ),
                button("Стоп", self.voice.stop),
                None,
            )
        )
        self.info = label("Проверяю оборудование…", "", True)
        self.metrics = label("", "", True)
        self.pages[7].addWidget(self.info)
        self.pages[7].addWidget(self.metrics)
        self.pages[7].addWidget(button("Обновить", lambda: self.navigate(7)))
        self.mode = self.pref(
            11, "Производительность", "mode", MODES[1], MODES, self.animations
        )
        self.pref(11, "Анимация", "anim", True, after=self.animations).setToolTip(
            "Плавная смена страниц, подсветка кнопок и волна в такт речи. "
            "В экономичном и игровом режимах волна в ожидании неподвижна."
        )
        self.pref(
            11, "Непрозрачность виджета, %", "opacity", 90, (20, 100), self.animations
        )
        self.pref(11, "Сворачивать в трей при закрытии", "tray", True)
        self.pref(11, "Снижать нагрузку в полноэкранных приложениях", "gaming", True)
        self.pref(11, "Уведомлять о нехватке ресурсов", "alerts", True)
        self.pref(11, "Порог загрузки ЦП, %", "cpu_limit", 90, (50, 100))
        self.pref(11, "Минимум свободного места, ГБ", "disk_limit", 5, (1, 100))
        self.pref(11, "Заставка при запуске", "splash", True)
        self.quiet_box = self.pref(11, "Не беспокоить", "quiet", False)
        self.pref(11, "Начало тихих часов", "quiet_start", 23, (0, 23))
        self.pref(11, "Конец тихих часов", "quiet_end", 7, (0, 23))
        self.pref(
            11,
            "Глобальная клавиша микрофона",
            "hotkey",
            "Ctrl+Space",
            after=self.setup_hotkeys,
        )
        self.pref(
            11,
            "Использовать глобальную клавишу",
            "hot_enabled",
            True,
            after=self.setup_hotkeys,
        )

    def hotkey(self):
        # The OS shortcut is global even while a modal editor owns the keyboard.
        if QApplication.activeModalWidget() is not None and self.microphone in (
            "off",
            "continuous",
        ):
            return
        if self.microphone == "continuous":
            self.voice.stop(manual=True)
            self.reply.setText("Слушаю одну команду без имени.")
        else:
            self.toggle_mic()

    def setup_hotkeys(self):
        from .hotkeys import Hotkeys

        if getattr(self, "keys", None):
            self.keys.stop()
        bindings = []
        if self.db.get("hot_enabled", True):
            bindings.append(
                (
                    self.db.get("hotkey", "Ctrl+Space"),
                    lambda: self.bus.post.emit(self.hotkey),
                )
            )
        for sc in self.scenarios.all().values():
            if sc["hotkey"]:
                bindings.append(
                    (
                        sc["hotkey"],
                        lambda p=sc["phrases"][0]: self.bus.post.emit(
                            lambda: self.submit(p)
                        ),
                    )
                )
        self.keys = Hotkeys(bindings, lambda s: self.bus.event.emit("error", s))

    def can_edit_profile(self):
        if self.microphone != "off" or (
            self.voice.capture and self.voice.capture.is_alive()
        ):
            self.error("Сначала остановите микрофон.")
            return False
        return True

    def discard_enrollment(self):
        if self.can_edit_profile():
            self.profile.discard_samples()
            self.discard_button.hide()
            self.sample_info.setText(
                (
                    "Сохранённый профиль не изменён. "
                    if self.profile.path.exists()
                    else ""
                )
                + "Для регистрации запишите три образца. Первая фраза — "
                + self.enrollment_hint()
            )

    def reset_profile(self):
        if not self.can_edit_profile():
            return
        if (
            QMessageBox.question(
                self,
                "Голос",
                "Удалить профиль и образцы?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            if not self.can_edit_profile():
                return
            try:
                self.profile.reset()
            except OSError:
                self.error(
                    "Не удалось удалить голосовой профиль. Проверьте доступ к файлу."
                )
                return
            self.discard_button.hide()
            self.match_bar.setValue(0)
            self.probe_info.setText("Для проверки голоса запишите три образца.")
            self.sample_info.setText(
                "Запишите три образца. Первая фраза — " + self.enrollment_hint()
            )

    def open_setting(self, name):
        if not QDesktopServices.openUrl(QUrl("ms-settings:" + name)):
            self.error("Откройте параметры Windows вручную.")

    def choose_device(self, combo, key):
        index = combo.currentData()
        self.db.set(key + "_name", combo.currentText() if index is not None else "")
        self.db.set(key, index)
        if key == "input":
            if self.microphone == "continuous":
                self.voice.stop()
                self.voice.mute()
                self.restart_input = True
            self.sync_input()

    def resume_input(self):
        if self.quitting or self.db.get("hard_mute", False) or self.microphone != "off":
            return
        if self.voice.capture and self.voice.capture.is_alive():
            QTimer.singleShot(100, self, self.resume_input)
            return
        self.toggle_mic("continuous")

    def detected(self, data):
        self.hardware, audio = data
        self.suggestion.setText(
            "По объёму ОЗУ и месту на диске   •   " + self.hardware["Для диалога"]
        )
        self.info.setText("\n".join(f"{k}   •   {v}" for k, v in self.hardware.items()))
        if self.db.get("mode") is None:
            self.mode.setCurrentText(self.hardware["Рекомендация"])
        if not self.audio and not self.audio_refreshing:
            self.set_audio(audio)

    def refresh_audio(self):
        if self.audio_refreshing:
            self.audio_pending = True
            return
        self.audio_refreshing = True
        self.audio_pending = False

        def update(audio):
            self.audio_refreshing = False
            if audio is None:
                self.audio_pending = True
            else:
                self.set_audio(audio)

        self.job(lambda: devices(refresh=True), update, lambda _: update([]))

    def check_audio_changes(self):
        stamp = audio_status.system_snapshot()
        if stamp is None:
            return
        changed = self.audio_stamp is not None and self.audio_stamp != stamp
        self.audio_stamp = stamp
        if changed:
            self.audio_pending = True
            if stamp[0] and self.microphone != "off":
                self.voice.mute()
                self.event_received("mic_issue", Issue.DENIED)
            elif not stamp[1] and self.microphone != "off":
                # In continuous mode the worker remains cancellable during
                # reconnect. It must close its stream before refreshing PortAudio.
                if self.microphone == "continuous":
                    self.voice.input_missing()
                else:
                    self.voice.mute()
                self.event_received("mic_issue", Issue.MISSING)
        if (
            self.audio_pending
            and not self.audio_refreshing
            and self.microphone == "off"
            and not self.voice.playing.is_set()
        ):
            self.refresh_audio()

    def set_audio(self, audio):
        self.audio = audio
        for c, k, idx in [(self.inputs, "input", 2), (self.outputs, "output", 3)]:
            c.blockSignals(True)
            c.clear()
            c.addItem("По умолчанию", None)
            for a in self.audio:
                if a[idx]:
                    c.addItem(a[1], a[0])
            selected = self.db.get(k)
            name = self.db.get(k + "_name")
            index = c.findData(selected)
            if selected is not None and (
                index < 0 or name and c.itemText(index) != name
            ):
                c.addItem("Недоступно • " + (name or str(selected)), selected)
                index = c.count() - 1
                c.model().item(index).setEnabled(False)
            c.setCurrentIndex(max(0, index))
            c.blockSignals(False)
        self.sync_input()

    def sync_input(self):
        if self.microphone != "off":
            return
        old = self.input_issue
        if audio_status.denied():
            self.input_issue = Issue.DENIED
        elif not any(a[2] for a in self.audio):
            self.input_issue = Issue.MISSING
        elif self.inputs.currentText().startswith("Недоступно"):
            self.input_issue = Issue.CHANGED
        else:
            self.input_issue = None
        if old and old != self.input_issue and self.notice.text() == old.hint:
            self.notice.hide()
        text = (
            self.input_issue.hint
            if self.input_issue
            else (
                "Микрофон доступен. Нажмите «Говорить», чтобы начать."
                if old
                else "Проверка микрофона работает без моделей и голосового профиля. Звук не сохраняется."
            )
        )
        if self.input_info.text() != text:
            self.input_info.setText(text)
        self.event_received("mic", "off")

    def frame_rate(self):
        mode = self.db.get("mode", MODES[1])
        eco = mode in (MODES[0], "Игровой") or self.last_game
        state = self.core.state
        idle = state in ("Сон", "Ожидание") or (
            state == "Слушаю" and self.microphone in ("starting", "continuous")
        )
        # Keep state captions, input levels and wake events live. Only the
        # decorative ribbon should sleep during economy/game standby.
        animate = self.db.get("anim", True) and not (eco and idle)
        self.voice.visualize_input = animate and state == "Слушаю"
        if not animate:
            self.core.envelope.reset()
        for c in (self.core, self.floating, self.bars):
            c.anim = animate
            if animate:
                interval = (
                    180
                    if state == "Сон"
                    else 100
                    if eco
                    else 40
                    if state == "Ожидание"
                    else 16
                    if mode == MODES[2]
                    else 25
                )
                if c.isVisible():
                    c.timer.start(interval)
                else:
                    c.timer.setInterval(interval)
            else:
                c.timer.stop()
            c.update()

    def finish_transitions(self):
        self.stack.finish()
        self.rail_light.finish()
        self.heading.reveal.stop()
        self.state_text.reveal.stop()
        self.entry.focus.stop()

    def animations(self):
        active = self.db.get("anim", True)
        transitions = (
            active
            and self.db.get("mode") not in (MODES[0], "Игровой")
            and not self.last_game
        )
        self.setProperty("transitions", transitions)
        if not transitions:
            self.finish_transitions()
        self.frame_rate()
        self.floating.setWindowOpacity(self.db.get("opacity", 90) / 100)

    def model_page(self):
        l = self.pages[9]
        l.addWidget(
            label(
                "Для голосовых команд установите набор речи. Для чата выберите одну Qwen3.",
                "muted",
                True,
            )
        )
        self.whisper_button = button(
            "Whisper · установить или импортировать",
            lambda: self.speech_dialog("whisper"),
            "chip",
        )
        l.addWidget(row(self.whisper_button, None))
        self.model_buttons = {}
        self.remove_buttons = {}
        self.model_rows = {}
        self.removing_model = None
        self.needs_repair = set()
        self.ru_checked = False
        self.model_request = 0
        self.retry_request = None
        self.retry_button = button("Повторить", self.retry_download, "chip")
        self.retry_button.hide()
        self.downloading = False
        self.model_status = label("", "muted", True)
        self.model_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.pack_button = button(
            "Скачать голосовой набор", lambda: self.download(SPEECH_PACK), "action"
        )
        self.local_pack_button = button("Из архива", self.select_speech_pack)
        self.local_pack_button.setToolTip(
            "Голосовой набор AKI, оригинальный ZIP Vosk или GigaAM v4 в tar.bz2"
        )
        self.gguf_button = button("Из GGUF", self.select_gguf)
        self.gguf_button.setToolTip(
            "Установить скачанный файл Qwen или проектор из каталога AKI"
        )
        self.voice_next = button(
            "Настроить голос и профиль", lambda: self.navigate(6), "chip"
        )
        self.use_model = button("", self.use_verified_model, "chip")
        self.use_model.hide()
        self.cancel_download = threading.Event()
        self.pause_button = button("Приостановить", self.cancel_download.set)
        self.pause_button.setEnabled(False)
        self.model_actions = QBoxLayout(QBoxLayout.LeftToRight)
        self.model_actions.setSpacing(8)
        self.model_actions.addWidget(row(self.pack_button, self.pause_button, None))
        self.model_actions.addWidget(
            row(self.local_pack_button, self.gguf_button, None)
        )
        l.addLayout(self.model_actions)
        l.addWidget(self.model_status)
        l.addWidget(self.retry_button)
        l.addWidget(self.use_model)
        l.addWidget(self.voice_next)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.progress.hide()
        l.addWidget(self.progress)
        for key in CAT:
            item = ModelRow(self, key)
            self.model_rows[key] = item
            self.model_buttons[key] = item.install
            self.remove_buttons[key] = item.remove
            l.addWidget(item)
        self.choose_models_button = button("Другая папка", self.choose_models)
        self.default_models_button = button(
            "По умолчанию", lambda: self.choose_models(True)
        )
        self.suggestion = label("", "muted", True)
        l.addWidget(self.suggestion)
        self.llm_choice = self.pref(
            9,
            "Диалоговая модель",
            "llm",
            "Отключена",
            ["Отключена"] + [k for k in CAT if k.startswith("Qwen3 ")],
            after=lambda: self.job(self.engine.ai.unload),
        )
        self.transcriber_choice = self.pref(
            9,
            "Диктовка и расшифровка WAV",
            TRANSCRIBER,
            BASIC,
            [BASIC, GIGA],
            after=lambda: self.job(self.transcripts.rec.unload),
        )

        def unload():
            self.engine.ai.unload()
            self.voice.pool.unload()
            self.transcripts.rec.unload()
            with self.voice.rec.guard:
                self.voice.rec.model = self.voice.rec.spk = self.voice.rec.extractor = (
                    None
                )

        l.addWidget(button("Выгрузить из памяти", lambda: self.job(unload)))
        l.addWidget(
            label(
                "В «Диалогах» нажмите «Диктовать». Перепроверка команд GigaAM включается отдельно в разделе «Голос».",
                "muted",
                True,
            )
        )

        self.folder_info = label("", "muted", True)
        self.folder_info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.show_model_folder()
        l.addWidget(self.folder_info)
        l.addWidget(row(self.choose_models_button, self.default_models_button, None))
        self.models_ready()

    def fit_model_actions(self):
        # The wide navigation rail takes back 130 px at 1020. Leave space for
        # the scroll bar and for the Windows font before the page is polished.
        margins = self.layout_right.contentsMargins()
        available = (
            self.width() - self.rail.width() - margins.left() - margins.right() - 32
        )
        bar = self.model_actions
        required = bar.spacing() + sum(
            bar.itemAt(i).widget().sizeHint().width() for i in range(bar.count())
        )
        bar.setDirection(
            QBoxLayout.LeftToRight
            if available >= max(900, required)
            else QBoxLayout.TopToBottom
        )

    def remove_model(self, key):
        request_removal(self, key)

    def enable_model_actions(self, enabled):
        for control in (
            self.pack_button,
            self.local_pack_button,
            self.gguf_button,
            self.choose_models_button,
            self.default_models_button,
            self.retry_button,
            self.use_model,
            *self.model_buttons.values(),
            *self.remove_buttons.values(),
        ):
            control.setEnabled(enabled)

    def show_model_folder(self):
        current = self.voice.root
        pending = Path(self.db.get("model_directory") or self.db.root / "models")
        text = f"Папка моделей   •   {current}"
        if pending != current:
            text += f"\nПри следующем запуске   •   {pending}"
        self.folder_info.setToolTip(text)
        self.folder_info.setText(text.replace("\\", "/"))

    def choose_models(self, reset=False):
        target = ""
        if not reset:
            selected = QFileDialog.getExistingDirectory(
                self, "Выберите диск или папку для каталога AKI-models"
            )
            if not selected:
                return
            try:
                target = str(prepare_folder(selected))
            except (ValueError, OSError, RuntimeError) as e:
                self.error(str(e))
                return
        self.db.set("model_directory", target)
        self.show_model_folder()
        self.model_status.setText(
            "Папка изменится после выхода из AKI и повторного запуска. Файлы остаются на месте."
        )

    def select_speech_pack(self):
        path = QFileDialog.getOpenFileName(
            self,
            "Установить голосовой набор или GigaAM без сети",
            "",
            "Архивы речи (*.zip *.tar.bz2)",
        )[0]
        if path:
            self.download(
                GIGA if path.lower().endswith(".tar.bz2") else zip_keys(Path(path)),
                archive=Path(path),
            )

    def select_gguf(self):
        path = QFileDialog.getOpenFileName(
            self,
            "Выберите GGUF из каталога AKI",
            "",
            "Qwen3, Qwen2.5-VL или проектор (*.gguf)",
        )[0]
        if path:
            self.download((), gguf=Path(path))

    def use_verified_model(self):
        key = self.use_model.property("verified")
        if key == GIGA and valid(self.voice.root, GIGA):
            self.transcriber_choice.setCurrentText(GIGA)
            self.model_status.setText("Для диктовки и WAV выбрана GigaAM v4.")
        elif (
            key
            and key in CAT
            and key.startswith("Qwen3 ")
            and valid(self.voice.root, key)
        ):
            self.llm_choice.setCurrentText(key)
            self.model_status.setText(
                "Для диалога выбрана " + key + ". Загрузка в память при первом вопросе."
            )
        else:
            self.model_status.setText("Файл недоступен. Проверьте модель ещё раз.")
        self.use_model.hide()

    def retry_download(self):
        if self.retry_request:
            self.download(*self.retry_request)

    def retry_offer(self, keys, archive=None, gguf=None):
        self.retry_request = (keys, archive, gguf)
        self.retry_button.show()
        self.stack.widget(9).ensureWidgetVisible(self.retry_button)

    def check_existing_ru(self):
        if not valid(self.voice.root, "Речь RU"):
            return
        generation = self.model_request

        def complete(message=None):
            if generation != self.model_request or self.downloading:
                return
            self.ru_checked = not message
            if message:
                self.needs_repair.add("Речь RU")
                self.model_status.setText(message)
                self.retry_offer(("Речь RU",))
            if not self.removing_model:
                self.models_ready()

        self.job(lambda: check_ru(self.voice.root), complete, complete)

    def model_available(self, key, *, full=False):
        return (key == "Silero TTS" and self.voice.has_builtin(full=full)) or valid(
            self.voice.root, key, full=full
        )

    def models_ready(self):
        self.downloading = False
        self.pause_button.setEnabled(False)
        self.enable_model_actions(True)
        self.pause_button.setText("Приостановить")
        self.voice_next.setVisible(
            self.ru_checked
            and all(
                self.model_available(key) and key not in self.needs_repair
                for key in SPEECH_PACK
            )
        )
        self.pack_button.setText(
            "Установить речь без сети"
            if bundled(SPEECH_PACK)
            else "Скачать голосовой набор"
        )
        self.fit_model_actions()
        for k, b in self.model_buttons.items():
            exists = self.model_available(k)
            b.setText(
                "Восстановить"
                if k in self.needs_repair
                else "Проверить"
                if exists
                else "Из комплекта"
                if bundled((k,))
                else "Скачать"
            )
            path = self.voice.root / CAT[k].file
            builtin = k == "Silero TTS" and self.voice.has_builtin()
            try:
                local = path.exists() and not (
                    builtin and path.samefile(self.voice.builtin)
                )
            except OSError:
                local = False
            self.model_rows[k].refresh(
                available=exists,
                builtin=builtin,
                local=local,
                repair=k in self.needs_repair,
            )
        if not self.model_status.text():
            self.model_status.setText(
                "Русский голос встроен. Стартовый набор с Vosk, WeSpeaker и VAD · 75 МБ."
                if self.voice.has_builtin()
                else "Речь RU, WeSpeaker, VAD и TTS   •   115,1 МБ   •   для личного использования"
            )

    def download(self, selection, archive=None, gguf=None):
        if self.downloading or self.removing_model:
            return
        keys = (selection,) if isinstance(selection, str) else tuple(selection)
        self.model_request += 1
        self.retry_button.hide()
        self.retry_request = None
        verify_only = (
            not archive
            and len(keys) == 1
            and keys[0] not in self.needs_repair
            and self.model_available(keys[0])
        )
        if not verify_only and not archive and not gguf:
            media = bundled(keys)
            if media:
                if media.suffix.lower() == ".gguf":
                    gguf = media
                else:
                    archive = media
                    if set(keys) <= set(SPEECH_PACK):
                        keys = SPEECH_PACK
        self.downloading = True
        if "Речь RU" in keys:
            self.ru_checked = False
            self.voice_next.hide()
        self.enable_model_actions(False)
        self.use_model.hide()
        self.pause_button.setText("Отменить" if archive or gguf else "Приостановить")
        self.pause_button.setEnabled(not verify_only)
        self.cancel_download.clear()
        self.progress.setValue(0)
        self.progress.show()
        self.model_status.setText("Проверяю файлы…")
        total = sum(CAT[k].size for k in keys)

        failures = {}

        def transfer():
            if verify_only:
                if not self.model_available(keys[0], full=True):
                    return False
                if keys == ("Речь RU",):
                    check_ru(self.voice.root)
                return True
            done = 0
            last = -1

            current = keys[0] if keys else "GGUF"
            source = "Установка с диска" if archive or gguf else "Проверка"

            def notice(text):
                nonlocal source
                source = text
                message = f"{current}   ·   {text}"
                self.bus.post.emit(lambda: self.model_status.setText(message))

            def progress(n, size):
                nonlocal last
                if self.cancel_download.is_set() or self.quitting:
                    raise InterruptedError(
                        "Импорт отменён."
                        if archive or gguf
                        else "Загрузка приостановлена. Продолжите кнопкой скачивания."
                    )
                pct = (
                    n * 100 // size
                    if archive or gguf
                    else (done + n * CAT[current].size // size) * 100 // total
                )
                pct = min(99, pct)
                if pct != last:
                    last = pct
                    self.bus.post.emit(lambda: self.progress.setValue(pct))
                    if not archive and not gguf:
                        text = f"{current}   ·   {source}   ·   {n * 100 // size}%"
                        self.bus.post.emit(lambda: self.model_status.setText(text))

            progress.notice = notice

            if gguf:
                notice("Проверка SHA-256 и импорт с диска")
                return import_gguf(self.voice.root, gguf, progress)
            if archive:
                if keys == (GIGA,):
                    return install_archive(self.voice.root, archive, progress)
                if len(keys) == 1:
                    return download_model(
                        self.voice.root, keys[0], progress, source=archive
                    )
                current = "Голосовой набор"
                notice("Распаковка и проверка файлов")
                return install_pack(self.voice.root, archive, progress)
            for key in keys:
                current = key
                notice("Проверка")
                progress(0, CAT[key].size)
                try:
                    if key == "Silero TTS" and self.voice.has_builtin(full=True):
                        progress(CAT[key].size, CAT[key].size)
                    else:
                        download_model(self.voice.root, key, progress)
                except InterruptedError:
                    raise
                except (ValueError, OSError) as exc:
                    failures[key] = (
                        str(exc)
                        if isinstance(exc, ValueError)
                        else "Проверьте доступ к сети и папке моделей."
                    )
                    continue
                done += CAT[key].size

        def fail(msg):
            retry_keys = tuple(failures) or keys
            if not self.cancel_download.is_set():
                if "Речь RU" in retry_keys:
                    self.needs_repair.add("Речь RU")
                self.retry_offer(retry_keys, archive, gguf)
            self.models_ready()
            self.model_status.setText(msg)
            if not self.cancel_download.is_set():
                self.progress.setValue(0)
                self.progress.hide()
                self.set_state("Ошибка")
                self.error_timer.start(2000)

        def finished(result):
            if verify_only and not result:
                self.needs_repair.add(keys[0])
                fail(
                    f"{keys[0]} • SHA-256 не совпадает. Для повторной загрузки нажмите «Восстановить»."
                )
                return
            ready = (result,) if gguf else tuple(k for k in keys if k not in failures)
            self.needs_repair.difference_update(ready)
            if "Речь RU" in ready:
                self.ru_checked = True
            if failures:
                prefix = (
                    "Проверено по SHA-256 · " + ", ".join(ready) + ". " if ready else ""
                )
                first = next(iter(failures.values()))
                hint = (
                    "«Из GGUF»"
                    if keys[0].startswith("Qwen") or keys[0] == "Проектор VL"
                    else "«Из архива»"
                )
                fail(
                    prefix
                    + "Не установлено · "
                    + ", ".join(failures)
                    + ". "
                    + first
                    + " Для установки без сети нажмите "
                    + hint
                    + "."
                )
                return
            self.models_ready()
            self.progress.setValue(100)
            self.model_status.setText(
                "Проверено по SHA-256   •   "
                + ", ".join(ready)
                + ("   •   Vosk запущен" if "Речь RU" in ready else "")
            )
            if ready == (GIGA,) and self.transcriber_choice.currentText() != GIGA:
                self.use_model.setProperty("verified", GIGA)
                self.use_model.setText("Выбрать GigaAM v4 для диктовки и WAV")
                self.use_model.show()
            elif (
                len(ready) == 1
                and ready[0].startswith("Qwen3 ")
                and self.llm_choice.currentText() != ready[0]
            ):
                self.use_model.setProperty("verified", ready[0])
                self.use_model.setText("Выбрать " + ready[0] + " для диалога")
                self.use_model.show()

        self.job(transfer, finished, fail)

    def tick(self):
        if self.stack.currentIndex() == 12:
            self.refresh_diagnostics()
        if os.name == "nt" and time.monotonic() >= self.next_audio_check:
            self.next_audio_check = time.monotonic() + 3
            self.check_audio_changes()
        self.phone_heartbeat()
        self.clock.setText(datetime.now().strftime("%H:%M"))
        from .productivity import quiet

        if time.monotonic() >= self.next_poll:
            self.next_poll = time.monotonic() + 10
            from .hardware import poll

            self.job(lambda: poll(self.db.root), self.health)
        if not quiet(self.db, datetime.now().hour) and not self.engine.sleeping:
            now = time.time()
            if self.db.get("warning", False):
                for i, text, due, _ in self.db.rows("alarm"):
                    if i not in self.warned and 290 < due - now <= 300:
                        self.warned.add(i)
                        self.notify("Через пять минут • " + text)
            due = self.db.take_due(now)
            if due:
                self.notify(" • ".join(due))
                if self.kind.currentData() == "alarm":
                    self.refresh()

    def health(self, data):
        from .productivity import quiet

        cpu, disk, fullscreen = data
        game = fullscreen and self.db.get("gaming", True)
        if self.last_game != game:
            self.last_game = game
            self.voice.game = game
            if game:
                self.job(self.voice.pool.release_whisper)
            self.animations()
        now = time.monotonic()
        if cpu >= self.db.get("cpu_limit", 90):
            self.high_since = self.high_since or now
        else:
            self.high_since = None
        if (
            not self.db.get("alerts", True)
            or self.engine.sleeping
            or quiet(self.db, datetime.now().hour)
            or self.last_alert
            and now - self.last_alert < 1800
        ):
            return
        if disk < self.db.get("disk_limit", 5):
            self.notify(f"Свободно {disk:.1f} ГБ на диске AKI.")
        elif self.high_since and now - self.high_since >= 120:
            self.notify(f"Высокая загрузка ЦП более двух минут • {cpu:.0f}%.")
        else:
            return
        self.last_alert = now

    def notify(self, text):
        self.mobile.notifications.appendleft(text)
        self.db.add("event", "Уведомление показано")
        self.notice.setText(text)
        self.notice.show()
        self.notice_timer.start(30000)
        if self.db.get("chime", True):
            QApplication.beep()
        if self.tray:
            self.tray.showMessage("AKI", text)
        if self.voice.speech_enabled() and not self.busy and self.voice.can_speak():
            self.voice.speak(text)

    def extras(self):
        from .scenarios import editor

        editor(self)
        from .mobile import panel

        panel(self)
        from .updates import panel as update_panel

        update_panel(self)
        from .onboarding import setup

        setup(self)
        self.autorun = self.pref(
            11, "Запускать вместе с Windows", "autorun", False, after=self.set_autorun
        )
        self.autorun.setEnabled(os.name == "nt")
        if os.name != "nt":
            self.autorun.setToolTip("Автозапуск доступен в Windows.")
        self.pref(
            11,
            "Видеоплощадка по умолчанию",
            "video_platform",
            "youtube",
            {"youtube": "YouTube", "ask": "Уточнять"},
        )
        self.pref(11, "Город для погоды", "city", "Москва")
        self.pref(11, "Звуковой сигнал уведомлений", "chime", True)
        self.pref(11, "Предупреждать за 5 минут до события", "warning", False)
        self.pages[4].addWidget(
            row(
                button(
                    "Открыть папку документов AKI",
                    lambda: QDesktopServices.openUrl(
                        QUrl.fromLocalFile(str(self.db.root / "Documents"))
                    ),
                ),
                button("Добавить файл", self.import_document),
                button("Расшифровать WAV", self.transcripts.pick),
                None,
            )
        )

    def set_autorun(self):
        from .control import autostart

        enabled = self.db.get("autorun")
        try:
            autostart(enabled)
        except Exception as err:
            self.db.set("autorun", not enabled)
            self.autorun.blockSignals(True)
            self.autorun.setChecked(not enabled)
            self.autorun.blockSignals(False)
            self.error(str(err))

    def import_document(self):
        from .files import import_document

        path = QFileDialog.getOpenFileName(
            self,
            "Скопировать в документы AKI",
            "",
            "Документы (*.txt *.md *.csv *.pdf *.docx *.wav *.png *.jpg *.jpeg)",
        )[0]
        if path:

            def ready(name):
                self.notice.setText("Копия добавлена • " + name)
                self.notice.show()
                self.notice_timer.start(10000)

            self.job(lambda: import_document(self.db.root / "Documents", path), ready)
