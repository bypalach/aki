"""A compact model catalogue and explicit confirmation for a single local copy."""

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout

from . import diagnostics as diag
from .art import icon
from .asr_manifest import FILES
from .model_removal import MIC_MODELS, inspect_copy, remove_copy
from .models import CAT, GIGA
from .motion import PreferenceSwitch
from .transcript_ui import BASIC, KEY

TITLES = {
    "Речь RU": "Речь RU · распознавание",
    "Диктор": "Диктор · WeSpeaker",
    "Диктор Vosk": "Диктор Vosk · старые профили",
    "Silero VAD": "Silero VAD · определение речи",
    "Silero TTS": "Silero TTS · озвучка",
    GIGA: "GigaAM v4 · команды, диктовка и WAV",
}


def size_label(size):
    for scale, unit, precision in ((10**9, "ГБ", 2), (10**6, "МБ", 1), (1000, "КБ", 1)):
        if size >= scale:
            return f"{size / scale:.{precision}f} {unit}".replace(".", ",")
    return f"{size} Б"


class ModelRow(QFrame):
    def __init__(self, window, key):
        from .ui import button, label

        super().__init__()
        self.key = key
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 11, 12, 11)
        layout.setSpacing(10)
        self.mark = label()
        self.mark.setFixedSize(26, 26)
        self.mark.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.mark)
        info = QVBoxLayout()
        info.setSpacing(3)
        self.title = label(TITLES.get(key, key), "modelName", True)
        self.details = label("", "modelDetails", True)
        info.addWidget(self.title)
        info.addWidget(self.details)
        layout.addLayout(info, 1)
        self.install = button("Скачать", lambda: window.download(key))
        self.install.setMinimumWidth(128)
        layout.addWidget(self.install)
        self.remove = button("", lambda: window.remove_model(key), "removeModel")
        self.remove.setIcon(icon(14, "#ed91b4", 20))
        self.remove.setIconSize(QSize(20, 20))
        self.remove.setFixedSize(40, 40)
        self.remove.setCursor(Qt.PointingHandCursor)
        description = f"Удалить локальную копию «{key}»"
        self.remove.setToolTip(description)
        self.remove.setAccessibleName(description)
        policy = self.remove.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.remove.setSizePolicy(policy)
        layout.addWidget(self.remove)

    def refresh(self, *, available, local, builtin, repair):
        model = CAT[self.key]
        self.remove.setVisible(local)
        self.install.setAccessibleName(f"{self.install.text()} · {self.key}")
        size = model.size
        if available and model.file in FILES:
            size = sum(n for n, _ in FILES[model.file].values())
        if builtin:
            state = "Встроенный голос и копия" if local else "Встроенный голос"
        elif repair or (local and not available):
            state = "Нужна проверка"
        elif available:
            state = "На диске"
        else:
            state = "К загрузке"
        self.details.setText(f"{state}   ·   {size_label(size)}   ·   {model.license}")
        glyph = 2 if self.key in TITLES else 1 if self.key.startswith("Qwen3 ") else 7
        self.mark.setPixmap(
            icon(glyph, "#ec96b6" if available else "#93869e").pixmap(22, 22)
        )
        name = "modelInstalled" if available else "modelAvailable"
        if self.objectName() != name:
            self.setObjectName(name)
            self.style().unpolish(self)
            self.style().polish(self)


def impact(window, key):
    if key in ("Диктор", "Диктор Vosk"):
        return "Профиль владельца сохранится. Для проверки с этой моделью потребуется установить её снова."
    if key == "Silero TTS":
        if window.voice.has_builtin():
            return "Встроенный голос останется доступен. Удалится только дополнительная копия."
        if window.speaker_choice.currentData() != "Windows":
            return "Озвучка Silero отключится. Её можно вернуть после установки голоса."
    if key == "Речь RU":
        return "Диктовка Vosk и старый профиль Vosk станут недоступны. С профилем WeSpeaker команды работают при наличии другого движка."
    if key == "Silero VAD":
        return "Для работы с микрофоном понадобится снова установить Silero VAD. Профиль сохранится."
    if key == GIGA:
        return (
            "Для диктовки понадобится Vosk. Перепроверка команд через GigaAM отключится."
        )
    if key == window.llm_choice.currentText():
        return "Диалоговая модель отключится. Локальные команды продолжат работать."
    if key in ("Qwen2.5-VL 7B", "Проектор VL"):
        return "Описание изображений будет недоступно до повторной установки."
    return "При необходимости модель можно будет установить снова."


class RemoveModelDialog(QDialog):
    def __init__(self, window, copy):
        from .ui import button, label, row

        super().__init__(window)
        self.setWindowTitle("AKI  •  Модели ИИ")
        self.setProperty("transitions", window.property("transitions"))
        self.setFixedWidth(490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        heading = label("ЛОКАЛЬНАЯ КОПИЯ    /    " + size_label(copy.size), "tag")
        layout.addWidget(heading)
        self.title = label(f"Удалить «{copy.key}»?", "title", True)
        layout.addWidget(self.title)
        self.info = label(impact(window, copy.key), wrap=True)
        layout.addWidget(self.info)
        self.location = label("", "muted")
        self.location.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.location.setToolTip(str(copy.path))
        self.location.setAccessibleName(str(copy.path))
        self.location.ensurePolished()
        self.location.setText(
            self.location.fontMetrics().elidedText(
                str(copy.path), Qt.ElideMiddle, self.width() - 50
            )
        )
        layout.addWidget(self.location)
        self.permanent = PreferenceSwitch("Удалить навсегда, минуя корзину")
        layout.addWidget(self.permanent)
        self.hint = label("", "muted", True)
        layout.addWidget(self.hint)
        self.cancel = button("Отмена", self.reject)
        self.apply = button("В корзину", self.accept, "destructive", 14)
        for b in (self.cancel, self.apply):
            b.setAutoDefault(False)
        self.cancel.setDefault(True)
        layout.addWidget(row(None, self.cancel, self.apply))
        self.cancel.setFocus()
        self.permanent.toggled.connect(self.mode)
        self.mode(False)

    def mode(self, permanent):
        self.apply.setText("Удалить навсегда" if permanent else "В корзину")
        self.hint.setText(
            "Отменить удаление не получится. Проверьте имя модели."
            if permanent
            else "Чтобы освободить место на диске, потом очистите корзину."
        )


def _after_removal(w, key):
    """Change only selections referring to the removed file, after OS success."""
    if key == "Речь RU":
        w.ru_checked = False
    if key == w.llm_choice.currentText():
        # The worker has already released this exact model under its own lock.
        with QSignalBlocker(w.llm_choice):
            w.llm_choice.setCurrentText("Отключена")
        w.db.set("llm", "Отключена")
    if key == GIGA:
        if w.transcriber_choice.currentText() == GIGA:
            with QSignalBlocker(w.transcriber_choice):
                w.transcriber_choice.setCurrentText(BASIC)
            w.db.set(KEY, BASIC)
        w.command_giga.setChecked(False)
    if key == "Silero TTS" and not w.voice.can_speak():
        w.speak_option.setChecked(False)
    w.needs_repair.discard(key)
    if w.use_model.property("verified") == key:
        w.use_model.setProperty("verified", None)
        w.use_model.hide()
    if w.retry_request and (key in w.retry_request[0] or w.retry_request[2]):
        w.retry_request = None
        w.retry_button.hide()
    w.progress.setValue(0)
    w.progress.hide()


def _busy(w, key):
    if w.downloading or w.removing_model:
        return "Дождитесь завершения операции с моделями."
    if key in MIC_MODELS:
        if w.microphone != "off":
            return "Сначала остановите микрофон на главной кнопкой «Отключить»."
        if w.transcripts.cancel is not None or w.voice_offer is not None:
            return "Завершите расшифровку или уточнение команды и повторите."
    if w.busy:
        return "Завершите текущую команду и повторите."
    return None


def request_removal(w, key):
    if message := _busy(w, key):
        return w.error(message)
    try:
        copy = inspect_copy(w.voice.root, key, w.voice.builtin)
    except (OSError, RuntimeError, ValueError) as exc:
        diag.trace(w.db, "MODEL_REMOVE_FAIL")
        w.models_ready()
        return w.error(
            str(exc)
            if isinstance(exc, ValueError)
            else "Проверьте доступ к папке модели."
        )
    dialog = RemoveModelDialog(w, copy)
    try:
        if not dialog.exec() or w.quitting:
            return
        permanent = dialog.permanent.isChecked()
    finally:
        dialog.deleteLater()
    # A voice command or a task may have started in the nested dialog event loop.
    if message := _busy(w, key):
        return w.error(message)

    w.removing_model = key
    if key == "Речь RU":
        w.model_request += 1
    w.enable_model_actions(False)
    w.model_status.setText(f"Удаляю локальную копию «{key}»…")
    w.model_buttons[key].setText("Удаление…")
    context = {
        "engine": w.engine,
        "voice": w.voice,
        "dictation": w.transcripts.rec,
        "mobile": w.mobile,
    }

    def work():
        try:
            remove_copy(copy, permanent=permanent, **context)
        except PermissionError:
            raise ValueError(
                "Файл занят или нет прав на удаление. Закройте другие программы и повторите."
            ) from None
        except OSError:
            raise ValueError(
                "Проверьте доступ к папке модели и повторите удаление."
            ) from None

    def finish(error=None):
        w.removing_model = None
        if error:
            diag.trace(w.db, "MODEL_REMOVE_FAIL")
            message = f"Не удалось удалить «{key}». {error}"
        else:
            diag.trace(w.db, "MODEL_REMOVED")
            _after_removal(w, key)
            result = "удалена навсегда" if permanent else "перемещена в корзину"
            message = f"Локальная копия «{key}» {result}."
        w.models_ready()
        w.model_status.setText(message)
        w.notice.setText(message)
        w.notice.show()
        w.notice_timer.start(8000)

    w.job(work, failed=finish, done=finish)
