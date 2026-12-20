"""Guided first run reuses live controls and leaves downloads off until chosen."""

from PySide6.QtCore import QTimer, Qt, QPropertyAnimation
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect
from .art import Core
from .models import CAT, valid

STEPS = [
    (
        0,
        "Добро пожаловать, Палач",
        "Вводите команды с клавиатуры. Микрофон включается вручную. Озвучку можно отключить в разделе «Голос».",
    ),
    (
        7,
        "Проверка оборудования",
        "AKI проверит процессор, память и доступное место. Для работы достаточно CPU.",
    ),
    (
        6,
        "Микрофон и динамики",
        "Выберите вход и нажмите «Проверить микрофон · 4 с». Модели для этой проверки не нужны.",
    ),
    (
        6,
        "Голос ответа",
        "В сборке Windows уже есть русский голос Baya. Выберите «Послушать». Для озвучки не нужны микрофон и диалоговая модель.",
    ),
    (
        9,
        "Загрузка речи",
        "Установите голосовой набор кнопкой вверху. Для скачанного AKI-voice-ru.zip выберите «Из архива». Для текста речь не нужна.",
    ),
    (
        6,
        "Голосовой профиль",
        "Нажмите «Записать образец» три раза и каждый раз произнесите разную фразу. Сохраняется только зашифрованный вектор.",
    ),
    (
        11,
        "Режим работы",
        "Проверьте рекомендованный режим. Экономичный снижает частоту кадров и число потоков ИИ.",
    ),
    (
        9,
        "Диалоговая модель",
        "Скачайте одну Qwen3 или нажмите «Из GGUF». После проверки выберите её для диалога. Простые команды работают без неё.",
    ),
    (
        6,
        "Активация",
        "Кнопка и Ctrl+Space слушают одну фразу. Для постоянного режима нажмите «Слушать по имени». Свободное обращение включается отдельно.",
    ),
    (
        0,
        "Тестовая команда",
        "Введите «Который час?» или нажмите кнопку примера. Завершить настройку можно и без микрофона.",
    ),
]


def setup(w):
    from .ui import button, label, column, row

    card = QFrame()
    card.setObjectName("panel")
    l = column(card, 4)
    title = label("", "tag", True)
    body = label("", "muted", True)
    w.layout_right.insertWidget(1, card)

    def step(i):
        if i >= len(STEPS):
            w.db.set("onboarded", True)
            card.hide()
            w.navigate(0)
            return
        w.step = i
        page, name, details = STEPS[i]
        w.navigate(page)
        if i == 0:
            name = "Добро пожаловать, " + w.db.get("owner", "Палач")[:24]
        title.setText(f"{i + 1:02} / 10    " + name.upper())
        body.setText(details)
        prev.setEnabled(i > 0)
        nxt.setText("Завершить" if i == 9 else "Далее")
        card.show()
        if i == 3:
            w.stack.widget(page).ensureWidgetVisible(w.speaker_choice)
        if i == 5:
            w.stack.widget(page).ensureWidgetVisible(w.sample_info)
        if i == 7:
            w.stack.widget(page).ensureWidgetVisible(w.llm_choice)

    prev = button("Назад", lambda: step(w.step - 1), "chip")
    nxt = button("Далее", lambda: step(w.step + 1), "action")
    l.addWidget(row(title, button("Пропустить", lambda: step(10), "chip"), prev, nxt))
    l.addWidget(body)
    card.hide()
    w.wizard = step
    w.pages[11].addWidget(button("Повторить мастер настройки", lambda: step(0)))


def startup(w):
    from .ui import button, label, column

    def ready():
        w.stack.setCurrentIndex(0)
        if not w.db.get("onboarded"):
            w.wizard(0)
        if w.voice.speech_enabled() and w.voice.can_speak():
            w.voice.speak(w.greeting())
        if w.db.get("listen_start", False) and not w.db.get("hard_mute", False):
            w.toggle_mic("continuous")

    if not w.db.get("splash", True) or not w.db.get("anim", True):
        ready()
        return
    splash = QFrame(w)
    splash.setStyleSheet("QFrame#intro{background:#0e0d13}")
    splash.setObjectName("intro")
    splash.setGeometry(w.rect())
    inner = column(splash, 50)
    brand = label("AKI", "brand")
    brand.setAlignment(Qt.AlignCenter)
    inner.addWidget(brand)
    core = Core()
    inner.addWidget(core, 1)
    status = label("Проверка компонентов…", "tag")
    status.setAlignment(Qt.AlignCenter)
    inner.addWidget(status)

    def close():
        if splash.isHidden():
            return
        splash.hide()
        core.timer.stop()
        ready()

    inner.addWidget(button("Пропустить", close, "chip"))
    splash.show()
    splash.raise_()
    effect = QGraphicsOpacityEffect(splash)
    splash.setGraphicsEffect(effect)
    fade = QPropertyAnimation(effect, b"opacity", splash)
    fade.setDuration(450)
    fade.setStartValue(1.0)
    fade.setEndValue(0.0)
    fade.finished.connect(close)
    QTimer.singleShot(
        950,
        splash,
        lambda: status.setText(
            "Хранилище готово  •  "
            + str(
                sum(
                    valid(w.voice.root, k) and (k != "Речь RU" or w.ru_checked)
                    for k in CAT
                )
            )
            + " моделей на диске"
        ),
    )
    QTimer.singleShot(1550, splash, fade.start)
