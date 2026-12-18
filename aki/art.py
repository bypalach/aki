"""Resolution-independent core, navigation glyphs and mini controller."""

from math import sin, cos, pi
import time, random
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF
from PySide6.QtGui import (
    QPainter,
    QPen,
    QColor,
    QRadialGradient,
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
    "M12 2L22 21L12 17L2 21Z M12 10V17",
]


def icon(i, color="#adb0bd", size=24):
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[i]}" fill="none" stroke="{color}" stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round"/></svg>'.encode()
    ).render(p)
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


STYLE = """
QWidget {color:#E8E8E8;font-family:"Segoe UI","DejaVu Sans";font-size:14px;background:transparent}
QMainWindow,QDialog,QMenu,QToolTip {background:#08090C}
#rail {background:#101116;border-right:1px solid #23242c}
#brand {font-size:30px;font-weight:700;letter-spacing:7px}
#title {font-size:25px;font-weight:600}
#tag {font-size:11px;letter-spacing:2px;font-weight:600;color:#FF5269}
#muted {font-size:13px;color:#a4a6b1}
#panel,QGroupBox {background:#101116;border:1px solid #24252d;border-radius:16px;padding:12px}
QGroupBox {margin-top:16px;padding-top:23px}
QGroupBox::title {subcontrol-origin:margin;left:13px;top:3px;color:#ff6077}
QPushButton,QToolButton,QComboBox,QSpinBox,QDateTimeEdit,QLineEdit,QKeySequenceEdit,QTextEdit,QPlainTextEdit,QListWidget,QTextBrowser {
background:#191B22;border:1px solid #2a2c36;border-radius:9px;padding:9px;selection-background-color:#8B0017}
QComboBox QAbstractItemView,QMenu {background:#191B22;selection-background-color:#8B0017;padding:6px}
QPushButton {padding:10px 15px;font-weight:500}
QPushButton:hover,QToolButton:hover,QMenu::item:selected {background:#292b34;border-color:#555763}
QPushButton:disabled {color:#686977}
QLineEdit:focus,QPlainTextEdit:focus {border-color:#b82a42}
QPushButton#nav {text-align:left;padding:9px 11px;border:none;background:transparent;color:#b5b7c4}
QPushButton#nav:hover {background:#191B22}
QPushButton#nav:checked {background:#39121e;color:#ff6077;font-weight:600}
QPushButton#action {background:#D90429;border:1px solid #ff304f;color:white;font-weight:600}
QPushButton#action:hover {background:#fe2346}
QPushButton#chip {background:#14151b;color:#c0c1ce;font-size:13px;border-radius:16px;padding:7px 14px}
QPushButton#chip:hover {border-color:#b52b44;color:white}
QLineEdit#command {background:#121319;border-radius:14px;padding:15px;font-size:16px}
QCheckBox {spacing:10px;padding:6px 0}
QCheckBox::indicator {width:16px;height:16px;border:1px solid #515360;border-radius:5px;background:#191B22}
QCheckBox::indicator:checked {background:#FF304F;border-color:#ff7c8f}
QScrollArea {border:0}
QScrollBar:vertical {background:transparent;width:7px}
QScrollBar::handle:vertical {background:#353741;border-radius:3px;min-height:24px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
QListWidget::item {padding:8px}
QListWidget::item:selected {background:#451623}
QProgressBar {height:14px;border-radius:5px;background:#191B22;text-align:center}
QProgressBar::chunk {background:#b91331;border-radius:5px}
"""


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
        self.setMinimumSize(110, 110) if mini else self.setMinimumSize(155, 68)
        rng = random.Random(32)
        self.points = [
            (rng.random() * 2 * pi, rng.uniform(74, 166), rng.random())
            for _ in range(185)
        ]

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
        p.translate(self.width() / 2, self.height() / 2)
        scale = min(self.width(), self.height()) / (350 if self.mini else 404)
        p.scale(scale, scale)
        t = time.monotonic() - self.t0 if self.anim else 8
        k = min(1, t / 1.1)
        if self.state == "Сон":
            p.setOpacity(0.27)
        active = self.state in ("Ответ", "Слушаю")
        speed = {"Выполнение": 95, "Обработка": 68, "Слушаю": 22, "Ответ": 17}.get(
            self.state, 7
        )
        red = "#ff304f" if self.state != "Ошибка" else "#ffae72"

        def glow(r, stops):
            grad = QRadialGradient(0, 0, r)
            for v, c in stops:
                grad.setColorAt(v, QColor(c))
            p.setBrush(grad)
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(), r, r)
            p.setBrush(Qt.NoBrush)

        glow(198, [(0, "#651024"), (0.6, "#40050e"), (1, "#00000000")])

        def pen(c, w):
            p.setPen(QPen(QColor(c), w, Qt.SolidLine, Qt.RoundCap))

        def arc(r, a, l, c, w):
            pen(c, w)
            p.drawArc(QRectF(-r, -r, r * 2, r * 2), int(a * 16), int(l * 16))

        if not self.mini:
            for side in [-1, 1]:
                for j in range(32):
                    amp = self.values[j]
                    x = side * (194 + j * 5)
                    y = 1.2 + amp * 46
                    pen(red if amp > 0.04 else "#582331", 2)
                    p.drawLine(QPointF(x, -y), QPointF(x, y))
        p.save()
        p.scale(0.62 + 0.38 * k, 0.62 + 0.38 * k)
        for i in range(144):
            p.rotate(2.5)
            pen("#b74759" if i % 6 == 0 else "#59202a", 1.3)
            p.drawLine(0, 158, 0, 166 if i % 6 == 0 else 161)
        for i, (r, a, l, w, c) in enumerate(
            [
                (151, 26, 88, 2, "#8b0017"),
                (151, 154, 47, 3, red),
                (151, 222, 94, 1, "#ff7388"),
                (140, 90, 127, 6, "#c01432"),
                (140, 236, 76, 3, red),
                (140, 327, 90, 1, "#e27786"),
                (131, 0, 360, 1, "#742030"),
                (121, 36, 100, 2, "#ff5369"),
                (121, 191, 138, 4, "#8b0017"),
                (112, 18, 304, 1, "#e83955"),
            ]
        ):
            angle = a + t * speed * (1 if r % 2 else -1) * (1 + (151 - r) / 30)
            arc(r, angle, l, "#23ff153e", w + 7)
            arc(r, angle, l, c, w)
        for a, r, b in self.points:
            r += 140 * (1 - k) * b
            a += t * (0.11 + b * 0.11)
            pen("#ff6780" if b > 0.75 else "#9d152f", 0.6 + b * 1.9)
            p.drawPoint(QPointF(cos(a) * r, sin(a) * r))
        pulse = sin(t * 2) * 3 + (max(self.values) * 13 if active else 0)
        glow(
            98 + pulse,
            [
                (0, "#fc08090c"),
                (0.68, "#ff180610"),
                (0.85, "#abcc0022"),
                (1, "#00ff304f"),
            ],
        )
        for i in range(7):
            path = QPainterPath()
            for j in range(181):
                a = pi * j / 90
                r = (
                    80
                    + pulse
                    + sin(a * 3 + t + i * 0.55) * 5
                    + sin(5 * a - t * 1.7) * 3
                )
                q = QPointF(r * cos(a), r * sin(a))
                if j:
                    path.lineTo(q)
                else:
                    path.moveTo(q)
            pen("#caff304f" if i == 3 else "#65ff304f", 1.3)
            p.drawPath(path)
        p.restore()
        font = QFont("Segoe UI")
        font.setPixelSize(35)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        pen("#f8e8ec", 1)
        p.drawText(QRectF(-75, -36, 150, 72), Qt.AlignCenter, "A K I")
        if self.mini:
            font.setPixelSize(14)
            p.setFont(font)
            pen("#ff7488" if self.mic != "off" else "#aaa8b1", 1)
            p.drawText(
                QRectF(-78, 22, 156, 23),
                Qt.AlignCenter,
                "МИКР. ВЫКЛ"
                if self.mic == "off"
                else "ЗАПИСЬ"
                if self.mic == "record"
                else "МИКР. ВКЛ",
            )
        p.end()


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
