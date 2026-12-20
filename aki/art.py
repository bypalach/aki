"""Resolution-independent core, navigation glyphs and mini controller."""

from math import sin, pi
import time
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF
from PySide6.QtGui import (
    QPainter,
    QPen,
    QColor,
    QLinearGradient,
    QFont,
    QIcon,
    QPixmap,
    QPainterPath,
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
QPushButton#nav:checked {background:#301e2d;color:#fcf3fa;font-weight:600}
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
#micPill[active="true"] #micDot {color:#ed98b4}
#micPill[active="false"] #micDot {color:#92869c}
QCheckBox {spacing:10px;padding:6px 0}
QCheckBox::indicator {width:16px;height:16px;border:1px solid #594b62;border-radius:5px;background:#211a29}
QCheckBox::indicator:checked {background:#d77c9f;border-color:#f39cbc}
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


class Core(QWidget):
    def __init__(self, mini=False):
        super().__init__()
        self.mini = mini
        self.state = "Ожидание"
        self.values = [0] * 32
        self.t0 = time.monotonic()
        self.anim = True
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.setInterval(33)
        self.mic = "off"
        self.mic_issue = None
        self.setMinimumSize(110, 110) if mini else self.setMinimumSize(120, 42)

    def showEvent(self, event):
        super().showEvent(event)
        if self.anim:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            w, h = self.width(), self.height()
            if self.mini:
                self.badge(p, w, h)
            t = time.monotonic() - self.t0 if self.anim else 0
            start = min(1, t / 0.75) if self.anim else 1
            scale = min(1.35, w / 995, h / 335)
            y = min(h - 138 * scale, h * 0.66)
            if self.mini:
                scale = w / 1040
                y = h * 0.50
            p.translate(w * 0.022, y)
            p.scale(w * 0.956 / 960, scale)
            if self.state == "Сон":
                p.setOpacity(0.32)
            self.draw_wave(p, t, start)
        finally:
            p.end()

    def draw_wave(self, p, t, start):
        speed, strength = {
            "Слушаю": (1.15, 1),
            "Ответ": (1.8, 1.04),
            "Выполнение": (2.3, 0.96),
            "Обработка": (2, 0.88),
            "Сон": (0.28, 0.24),
            "Ошибка": (3, 0.8),
        }.get(self.state, (0.55, 0.90))
        phase = t * speed
        active = self.state in ("Слушаю", "Ответ")
        bins = self.values if active else (0,) * 32
        count = 9 if self.mini else 17
        accent = "#ff876b" if self.state == "Ошибка" else "#f39ab8"
        edges = []
        for j in range(count):
            z = j / (count - 1)
            weight = max(0, 1 - abs(z - 0.43) * 1.85)
            points = []
            for i, (x, top, bottom) in enumerate(RIBBON):
                taper = sin(pi * x / 960) ** 2
                energy = max(bins[2 * i - 2 : 2 * i], default=0)
                d = min(1, energy) * (18 + 13 * weight)
                drift = sin(phase + i * 0.95 + z) * taper
                pulse = 1 + (0.035 * sin(phase + z * 2) if self.anim else 0)
                base = top + (bottom - top) * z
                line = (
                    base * strength * pulse
                    + drift * 8
                    + d * taper * sin(i * 2.8 + phase + z * 3)
                )
                points.append((x + drift * 8 + taper * (0.5 - z) * 24, line * start))
            path = curve(points)
            if j == 0 or j == count - 1:
                edges.append(path)
            grad = QLinearGradient(0, 0, 960, 0)
            for offset, amount in (
                (0, 0.01),
                (0.12, 0.07),
                (0.28, 0.52),
                (0.40, 0.98),
                (0.55, 0.78),
                (0.70, 0.98),
                (0.85, 0.38),
                (0.95, 0.06),
                (1, 0.01),
            ):
                color = QColor(accent if weight > 0.46 else "#bf709e")
                color.setAlphaF(amount * (0.33 + 0.58 * weight**2))
                grad.setColorAt(offset, color)
            pen = QPen(grad, 0.8 + 0.48 * weight)
            pen.setCosmetic(False)
            p.setPen(pen)
            p.drawPath(path)
        area = edges[0]
        area.connectPath(edges[1].toReversed())
        area.closeSubpath()
        sheen = QLinearGradient(0, -94, 0, 128)
        for f, a in ((0, 0), (0.36, 23), (0.58, 18), (1, 0)):
            sheen.setColorAt(f, QColor(198, 69, 129, a))
        p.fillPath(area, sheen)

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
        p.drawText(QRectF(0, h * 0.66, w, h * 0.14), Qt.AlignCenter, self.state)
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
