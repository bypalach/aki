"""Resolution-independent core, navigation glyphs and mini controller."""

import time
from collections import deque
from math import exp, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

PATHS = [
    "M3 10L12 3L21 10V21H15V14H9V21H3Z",
    "M3 4H21V18H10L5 22V18H3Z M7 9H17M7 13H14",
    "M3 10V14M7 6V18M12 3V21M17 7V17M21 10V14",
    "M4 3H10V9H4Z M14 15H20V21H14Z M7 9V18H14 M14 6H21M18 3L21 6L18 9",
    "M3 6Q12 -1 21 6V18Q12 25 3 18Z M3 6Q12 13 21 6M3 12Q12 19 21 12",
    "M8 9A4 4 0 1 1 16 9A4 4 0 1 1 8 9 M4 21Q4 15 12 15Q20 15 20 21",
    "M8 6A4 4 0 0 1 16 6V11A4 4 0 0 1 8 11ZM4 11A8 8 0 0 0 20 11M12 19V22",
    "M2 4H22V18H2Z M8 22H16 M12 18V22M5 11H9L11 7L14 15L16 11H19",
    "M6 2H18V22H6ZM11 18H13",
    "M12 2L22 8V17L12 22L2 17V8ZM2 8L12 13L22 8M12 13V22",
    "M3 11A9 9 0 0 1 20 8L21 4M20 8H16M21 13A9 9 0 0 1 4 16L3 20M4 16H8",
    "M3 6H8 M12 6H21 M3 18H13 M17 18H21 M8 4H12V8H8Z M13 16H17V20H13Z",
    "M5 3H19V21H5Z M9 8H15M9 12H15M9 16H13",
    "M12 2L21 22L12 16L3 22Z M12 2V16",
    "M3 6H21 M9 6V3H15V6 M5.5 6L6.6 19Q6.8 21 8.6 21H15.4Q17.2 21 17.4 19L18.5 6 M10 10V17 M14 10V17",
]


def icon(i, color="#adb0bd", size=24):
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[i]}" fill="none" stroke="{color}" stroke-width="{1.15 if i == 13 else 1.65}" stroke-linejoin="round" stroke-linecap="round"/></svg>'.encode()
    ).render(p)
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


STYLE = """
QWidget {color:#f1ecf3;font-family:"Segoe UI","Noto Sans","DejaVu Sans";font-size:14px;background:transparent}
QMainWindow,QDialog,QMenu,QToolTip {background:#0e0d13}
#rail {background:#16131d;border-right:1px solid #2a2531}
#brand {font-size:26px;font-weight:700;letter-spacing:0.5px}
#title {font-size:25px;font-weight:700}
#state {font-size:34px;font-weight:700;color:#f6edf4}
#tag {font-size:10px;letter-spacing:0.6px;font-weight:600;color:#bc98ac}
#muted {font-size:13px;color:#b4abba}
#divider {background:#27222e}
#panel,QGroupBox {background:#18151e;border:1px solid #302737;border-radius:15px;padding:12px}
QGroupBox {margin-top:16px;padding-top:23px}
QGroupBox::title {subcontrol-origin:margin;left:13px;top:3px;color:#ec96b6}
QPushButton,QToolButton,QComboBox,QSpinBox,QDateTimeEdit,QLineEdit,QKeySequenceEdit,QTextEdit,QPlainTextEdit,QListWidget,QTextBrowser {
background:#201b27;border:1px solid #352c3e;border-radius:10px;padding:9px;selection-background-color:#80304f}
QComboBox QAbstractItemView,QMenu {background:#211c29;selection-background-color:#7f3557;padding:6px}
QPushButton {padding:10px 15px;font-weight:500}
QPushButton:hover,QToolButton:hover,QMenu::item:selected {background:#342536;border-color:#68455b}
QPushButton:disabled {color:#8e8196;background:#1b1721;border-color:#28212f}
QLineEdit:focus,QPlainTextEdit:focus,QPushButton:focus {border-color:#c57e9d}
QPushButton#nav {text-align:left;padding:0 6px 0 11px;border:none;background:transparent;color:#b4acbc;font-size:13px;font-weight:400;border-radius:8px}
QPushButton#nav:hover {background:#221c2a;color:#efe2ef}
QPushButton#nav:checked {background:transparent;color:#fcf3fa;font-weight:600}
QPushButton#action {background:#9a3b5d;border:1px solid #ac476c;color:white;font-weight:600}
QPushButton#action:hover {background:#b74870}
QPushButton#action:disabled {background:#45263a;border-color:#4d2c3c;color:#a58b99}
QPushButton#chip {background:#1a1721;color:#b4acbe;font-size:12px;font-weight:400;border-radius:10px;padding:7px 16px;border:1px solid #2b2532}
QPushButton#chip:hover {border-color:#955872;color:white}
QPushButton#chip:disabled {color:#6e627a}
QLineEdit#command {background:#18151f;border:1px solid #312938;border-radius:11px;padding:10px 16px;font-size:14px}
QLineEdit#command:focus {border-color:#9d5371}
#micPill {background:#211924; border:1px solid #342638; border-radius:14px}
#micPill[active="true"] {background:#291b29; border-color:#422c3d}
#micPill QLabel {font-size:12px;color:#d3c3d1}
QPushButton#removeModel {background:#1c1722;border:1px solid #392c3d;border-radius:10px;padding:0}
QPushButton#removeModel:hover,QPushButton#removeModel:focus {background:#3e2030;border-color:#b9537b}
QPushButton#removeModel:pressed {background:#552638}
QPushButton#removeModel:disabled {background:#18151e;border-color:#2a2330}
QPushButton#destructive {color:white;background:#a63659;border-color:#be4869}
QPushButton#destructive:hover {background:#bd4268}
QLabel#modelName {font-weight:600;color:#f3edf4}
QLabel#modelDetails {font-size:12px;color:#b9adc0}
QFrame#modelInstalled {background:#19151f;border:1px solid #302636;border-radius:12px}
QFrame#modelAvailable {background:#141119;border:1px solid #26212e;border-radius:12px}
QScrollArea {border:0}
QScrollBar:vertical {background:transparent;width:7px}
QScrollBar::handle:vertical {background:#45374c;border-radius:3px;min-height:24px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
QListWidget::item {padding:8px}
QListWidget::item:selected {background:#512c40}
QProgressBar {height:16px;border-radius:6px;background:#211b29;text-align:center;font-size:12px}
QProgressBar::chunk {background:#994364;border-radius:6px}
"""

# Positions of the two edges of the ribbon. Spacing narrows towards both ends.
RIBBON = (
    (0, 0, 0),
    (94, -1, -1),
    (152, 2, 5),
    (207, 7, 33),
    (246, 9, 48),
    (288, -17, 42),
    (350, -87, 34),
    (423, -58, 104),
    (497, -61, 114),
    (563, -38, 127),
    (605, -66, 78),
    (660, -96, -3),
    (715, -68, 9),
    (770, -22, 23),
    (827, -6, 7),
    (896, 0, 0),
    (960, 0, 0),
)


def curve(points):
    """Smooth cubic segments through all control points with horizontal tails."""
    path = QPainterPath(QPointF(*points[0]))
    for i in range(1, len(points)):
        a, b = points[i - 1], points[i]
        prev = points[max(0, i - 2)]
        after = points[min(i + 1, len(points) - 1)]
        path.cubicTo(
            a[0] + (b[0] - prev[0]) / 6,
            a[1] + (b[1] - prev[1]) / 6,
            b[0] - (after[0] - a[0]) / 6,
            b[1] - (after[1] - a[1]) / 6,
            *b,
        )
    return path


class Envelope:
    """Short-lived, timestamped bands shared by the three GUI visualizers."""

    def __init__(self):
        self.frames = deque(maxlen=64)
        self.reset()

    def reset(self):
        self.frames.clear()
        self.bands = self.target = (0.0, 0.0, 0.0)
        self.last = self.received = 0.0

    def feed(self, due, bars):
        # Low harmonics, middle frequencies and sibilants excite different crests.
        if len(bars) == 32:
            levels = (max(bars[:3]), max(bars[3:8]), max(bars[8:]))
            self.frames.append((due, tuple(min(1.0, max(0.0, x)) for x in levels)))

    def sample(self, now):
        dt = min(0.1, max(0.0, now - self.last))
        self.last = now
        while self.frames and self.frames[0][0] <= now:
            self.received, self.target = self.frames.popleft()
        if now - self.received > 0.085:
            self.target = (0.0, 0.0, 0.0)
        self.bands = tuple(
            end + (start - end) * exp(-dt / (0.028 if end > start else 0.105))
            for start, end in zip(self.bands, self.target)
        )
        return self.bands


# Speed, ribbon height, output voice, travelling pulse.
GESTURES = {
    "Ожидание": (0.73, 0.74, 0, 0),
    "Слушаю": (1.52, 0.9, 0, 0),
    "Ответ": (2.6, 0.57, 1, 0),
    "Обработка": (3.35, 0.48, 0, 1),
    "Синтез": (3.0, 0.58, 0.45, 1),
    "Выполнение": (4.2, 0.73, 0, 1),
    "Ошибка": (1.2, 0.64, 0, 0),
    "Сон": (0.32, 0.23, 0, 0),
}


def state_caption(state):
    return {"Ответ": "Говорю", "Синтез": "Готовлю голос"}.get(state, state)


class Core(QWidget):
    def __init__(self, mini=False, envelope=None):
        super().__init__()
        self.mini = mini
        self.state = "Ожидание"
        self.envelope = envelope or Envelope()
        self.t0 = self.last = time.monotonic()
        self.phase = 0.0
        self.gesture = GESTURES[self.state]
        self.anim = True
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.update)
        self.timer.setInterval(33)
        self.mic = "off"
        self.mic_issue = None
        self.setMinimumSize(110, 110) if mini else self.setMinimumSize(120, 42)

    def showEvent(self, event):
        super().showEvent(event)
        self.last = time.monotonic()
        self.gesture = GESTURES.get(self.state, GESTURES["Ожидание"])
        if self.anim:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def advance(self, now):
        target = GESTURES.get(self.state, GESTURES["Ожидание"])
        dt = min(0.12, max(0, now - self.last))
        self.last = now
        if not self.anim:
            self.gesture = target
            self.phase = 0
            return 1, (0, 0, 0)
        # Integrate phase instead of multiplying elapsed time by a new speed
        # on each state change. This also decouples motion from the frame rate.
        self.gesture = tuple(
            b + (a - b) * exp(-dt / 0.145) for a, b in zip(self.gesture, target)
        )
        self.phase = (self.phase + dt * self.gesture[0]) % (2 * pi)
        opening = 1 - max(0, 1 - (now - self.t0) / 0.82) ** 3
        return opening, self.envelope.sample(now)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            w, h = self.width(), self.height()
            if self.mini:
                self.badge(p, w, h)
            opening, bands = self.advance(time.monotonic())
            scale = min(1.35, w / 995, h / 350)
            y = min(h - 152 * scale, h * 0.62)
            if self.mini:
                scale = w / 1080
                y = h * 0.485
            p.translate(w * 0.022, y)
            p.scale(w * 0.956 / 960, scale)
            if self.state == "Сон":
                p.setOpacity(0.32)
            self.draw_wave(p, opening, bands)
        finally:
            p.end()

    def draw_wave(self, p, opening, bands):
        phase = self.phase
        _, height, voice, pulse = self.gesture
        low, middle, high = bands
        energy = 0.52 * low + 0.3 * middle + 0.18 * high
        travel = (phase / (2 * pi)) * 1.36 - 0.18
        count = 9 if self.mini else 17
        error = self.state == "Ошибка"
        accent = QColor("#ff987e" if error else "#ffacc9")
        edge = QColor("#d16f60" if error else "#ba75ac")
        if not error:
            accent.setGreen(round(166 + 43 * voice * energy))
            accent.setBlue(round(198 + 48 * pulse + 16 * voice))

        # Moving anchors keep both tips fixed. Shifting the whole stack of
        # splines together preserves the silk-like folds, even for loud vowels.
        anchors = []
        for x, top, bottom in RIBBON:
            u = x / 960
            taper = sin(pi * u) ** 2
            band = low if u < 0.42 else middle if u < 0.6 else high
            swell = taper * (0.72 * energy + 0.28 * band)
            crest = exp(-(((u - travel) / 0.15) ** 2)) * pulse
            bend = sin(4 * pi * u - phase)
            drift = (16 + 17 * voice + 18 * energy) * sin(3 * pi * u + phase)
            center = (top + bottom) * 0.5 * (height + 0.42 * swell)
            center += taper * (
                (13 + 14 * voice + 27 * energy) * bend
                + 7 * sin(7 * pi * u + phase)
                - 35 * crest
            )
            spread = (bottom - top) * (height + 0.48 * swell + 0.38 * crest)
            spread *= 1 + 0.075 * sin(phase + u * 7)
            anchors.append((x + drift * taper, center, spread, taper, u))

        paths = []
        for j in range(count):
            z = j / (count - 1) - 0.5
            points = []
            for x, center, spread, taper, u in anchors:
                twist = taper * sin(5 * pi * u + phase * 2 + z * 3)
                y = center + z * spread + twist * (6 + 11 * energy)
                # Softly round the highest peaks at the bottom of short windows.
                if y > 120:
                    y = 120 + 27 * (1 - exp((120 - y) / 27))
                points.append((x - z * 33 * taper, y * opening))
            paths.append(curve(points))

        area = QPainterPath(paths[0])
        area.connectPath(paths[-1].toReversed())
        area.closeSubpath()
        sheen = QLinearGradient(0, -105, 0, 138)
        for f, a in ((0, 0), (0.39, 24), (0.6, 15), (1, 0)):
            sheen.setColorAt(f, QColor(209, 83, 144, round(a * (1 + 0.9 * energy))))
        p.fillPath(area, sheen)

        focus = 0.5 + 0.31 * sin(phase)
        focus += (travel - focus) * pulse
        for j, path in enumerate(paths):
            z = j / (count - 1)
            weight = max(0, 1 - abs(z - 0.44) * 1.85)
            luminous = j == round((count - 1) * 0.44)
            grad = QLinearGradient(0, 0, 960, 0)
            color = QColor(accent if weight > 0.46 else edge)
            for offset, amount in (
                (0, 0.01),
                (0.13, 0.12),
                (0.28, 0.62),
                (0.4, 0.96),
                (0.55, 0.82),
                (0.7, 0.98),
                (0.85, 0.44),
                (0.95, 0.09),
                (1, 0.01),
            ):
                glow = exp(-(((offset - focus) / 0.13) ** 2))
                color.setAlphaF(
                    min(
                        1,
                        amount * (0.34 + 0.53 * weight**2 + 0.2 * glow + 0.19 * energy),
                    )
                )
                grad.setColorAt(offset, color)
            if luminous:
                p.save()
                p.setOpacity(p.opacity() * (0.072 + energy * 0.12))
                p.setPen(QPen(grad, 8 + 6 * energy))
                p.drawPath(path)
                p.restore()
            width = 0.86 + 0.48 * weight + (0.65 if luminous else 0)
            p.setPen(QPen(grad, width * (2.9 if self.mini else 1)))
            p.drawPath(path)

        if self.anim and (voice + pulse + energy > 0.05):
            # A bloom travels on the actual curve, fading before either tip.
            path = paths[round((count - 1) * 0.44)]
            position = min(1, max(0, focus))
            point = path.pointAtPercent(position)
            amount = min(1, pulse + 0.35 * voice + energy) * sin(pi * position)
            radius = 34 + 46 * energy
            light = QRadialGradient(point, radius)
            for f, a in ((0, 220), (0.04, 109), (0.27, 34), (1, 0)):
                light.setColorAt(f, QColor(255, 169, 210, round(a * amount)))
            p.setBrush(light)
            p.setPen(Qt.NoPen)
            p.drawEllipse(point, radius, radius)

    def badge(self, p, w, h):
        p.setPen(QPen(QColor("#59354c"), 1.2))
        p.setBrush(QColor("#ee17131f"))
        p.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), w * 0.21, w * 0.21)
        p.setBrush(Qt.NoBrush)
        font = QFont(self.font())
        font.setPixelSize(int(w * 0.13))
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#f4eaf2"))
        p.drawText(QRectF(0, h * 0.10, w, h * 0.22), Qt.AlignCenter, "AKI")
        font.setPixelSize(int(w * 0.085))
        p.setFont(font)
        p.drawText(
            QRectF(0, h * 0.66, w, h * 0.14),
            Qt.AlignCenter,
            state_caption(self.state),
        )
        font.setPixelSize(int(w * 0.068))
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor("#ee9ab7" if self.mic != "off" else "#b3a7bd"))
        p.drawText(
            QRectF(0, h * 0.78, w, h * 0.13),
            Qt.AlignCenter,
            ("Нет доступа" if self.mic_issue.name == "DENIED" else "Нет входа")
            if self.mic == "off" and self.mic_issue
            else "Микр. выкл."
            if self.mic == "off"
            else "Запись"
            if self.mic == "record"
            else "Микр. вкл.",
        )


class Floating(Core):
    def __init__(self, show_main):
        super().__init__(True)
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(180, 180)
        self.show_main = show_main
        self.setToolTip(
            "Перетащите мышью • колесо меняет размер • двойной щелчок открывает AKI"
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.windowHandle().startSystemMove()
        elif event.button() == Qt.RightButton:
            self.hide()

    def mouseDoubleClickEvent(self, event):
        self.show_main()

    def wheelEvent(self, event):
        w = max(
            110, min(480, self.width() + (12 if event.angleDelta().y() > 0 else -12))
        )
        self.resize(w, w)


class VoiceBars(QWidget):
    """Small live indicator when the main ribbon isn't in view."""

    def __init__(self, envelope):
        super().__init__()
        self.setFixedSize(30, 22)
        self.envelope = envelope
        self.setToolTip("Аки говорит")
        self.setAccessibleName("Аки говорит")
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)
        self.anim = True
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        if self.anim:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        now = time.monotonic()
        a, b, c = self.envelope.sample(now) if self.anim else (0.3, 0.65, 0.9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ed98b4"))
        for i, energy in enumerate((c, b, a, (b + a) / 2, (c + b) / 2)):
            h = 4 + energy * 14 + (1.2 * sin(now * 5 - i) if self.anim else 0)
            p.drawRoundedRect(QRectF(2 + 5.7 * i, 11 - h / 2, 3.1, h), 1.55, 1.55)
        p.end()


class MicLight(QWidget):
    """Use the existing home frame clock, never poll a microphone here."""

    def __init__(self, core):
        super().__init__()
        self.core = core
        self.setFixedSize(15, 18)
        self.active = False
        core.timer.timeout.connect(self.update)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        center = QPointF(7.5, 9)
        if self.active and self.core.anim:
            pulse = (1 + sin(3.7 * time.monotonic())) / 2
            p.setBrush(QColor(235, 128, 169, round(54 - 36 * pulse)))
            p.drawEllipse(center, 5 + 2.5 * pulse, 5 + 2.5 * pulse)
        p.setBrush(QColor("#ed98b4" if self.active else "#92869c"))
        p.drawEllipse(center, 4, 4)
        p.end()
