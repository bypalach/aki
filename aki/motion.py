"""Short, interruptible transitions for the native Qt interface."""

from math import hypot, pi, sin

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QRect,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)


def enabled(widget):
    return widget.isVisible() and widget.window().property("transitions") is True


def tween(parent, duration, step, finish=None):
    animation = QVariantAnimation(parent)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setDuration(duration)
    animation.setEasingCurve(QEasingCurve.OutCubic)
    animation.valueChanged.connect(step)
    if finish:
        animation.finished.connect(finish)
    return animation


class PreferenceSwitch(QCheckBox):
    """Keep native checkbox semantics, including Space, across the entire row."""

    def __init__(self, title):
        super().__init__(title)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.before_toggle = None
        self.slide = tween(self, 145, lambda _: self.update())
        self.toggled.connect(self._animate)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def nextCheckState(self):
        if self.before_toggle is None or self.before_toggle(self):
            super().nextCheckState()

    def _animate(self, checked):
        self.slide.stop()
        if enabled(self):
            self.slide.setStartValue(float(not checked))
            self.slide.setEndValue(float(checked))
            self.slide.start()
        self.update()

    def heightForWidth(self, width):
        bounds = QRect(0, 0, max(90, width - 66), 1000)
        return max(
            38,
            self.fontMetrics()
            .boundingRect(bounds, Qt.TextWordWrap, self.text())
            .height()
            + 14,
        )

    def minimumSizeHint(self):
        return QSize(150, 38)

    def sizeHint(self):
        return QSize(350, self.heightForWidth(350))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        active = self.isEnabled()
        t = float(on)
        if enabled(self) and self.slide.state() == QVariantAnimation.Running:
            t = self.slide.currentValue()
        if active and (self.underMouse() or self.hasFocus() or self.isDown()):
            p.setPen(QPen(QColor("#b67192"), 1) if self.hasFocus() else Qt.NoPen)
            p.setBrush(QColor("#352334" if self.isDown() else "#211b29"))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)
        if not active:
            p.setOpacity(0.55)
        y = (self.height() - 21) / 2
        p.setPen(QPen(QColor("#e486ab" if on else "#695874"), 1))
        p.setBrush(QColor("#b74972" if on else "#302736"))
        p.drawRoundedRect(QRectF(7, y, 37, 21), 10.5, 10.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff" if on else "#c0b2c7"))
        p.drawEllipse(QRectF(10 + 16 * t, y + 3, 15, 15))
        p.setPen(QColor("#f1ecf3"))
        p.drawText(
            self.rect().adjusted(57, 0, -9, 0),
            Qt.AlignVCenter | Qt.TextWordWrap,
            self.text(),
        )
        p.end()


class PageCover(QWidget):
    """Only the outgoing page is frozen. Input always goes to the live page."""

    def __init__(self, stack):
        super().__init__(stack)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.image = None

    def paintEvent(self, event):
        if self.image is None:
            return
        p = QPainter(self)
        p.setOpacity(min(1.0, (1 - self.progress) / 0.74))
        p.fillRect(self.rect(), QColor("#0e0d13"))
        p.setOpacity(max(0.0, 1 - self.progress / 0.62) ** 1.5)
        p.drawPixmap(0, round(-self.direction * 22 * self.progress), self.image)
        p.end()


class PageStack(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.cover = PageCover(self)
        self.slide = tween(self, 265, self._move, self.finish)

    def switch(self, index):
        previous = self.currentIndex()
        if index == previous:
            return
        self.finish()
        if not enabled(self):
            self.setCurrentIndex(index)
            return
        self.cover.image = self.currentWidget().grab()
        self.cover.direction = 1 if index > previous else -1
        self.setCurrentIndex(index)
        self.cover.setGeometry(self.rect())
        self._move(0)
        self.cover.show()
        self.cover.raise_()
        self.slide.start()

    def _move(self, progress):
        self.cover.progress = progress
        self.currentWidget().move(0, round(self.cover.direction * 21 * (1 - progress)))
        self.cover.update()

    def finish(self):
        self.slide.stop()
        self.cover.hide()
        self.cover.image = None
        if self.currentWidget() is not None:
            self.currentWidget().move(0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.cover.setGeometry(self.rect())

    def hideEvent(self, event):
        self.finish()
        super().hideEvent(event)


class RailLight(QWidget):
    """The selection glides between buttons in the scroll area's coordinates."""

    def __init__(self, rail):
        super().__init__(rail)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lower()
        self.target = None
        self.slide = tween(self, 245, self._move)
        self.slide.setEasingCurve(QEasingCurve.InOutCubic)

    def select(self, button):
        if self.target is button:
            return
        animate = self.target is not None and enabled(self)
        if self.target is not None:
            self.target.removeEventFilter(self)
        self.target = button
        button.installEventFilter(self)
        self.slide.stop()
        if animate:
            self.origin = self.geometry().center().y()
            self.slide.start()
        else:
            self.finish()

    def finish(self):
        self.slide.stop()
        if self.target is not None:
            self.setGeometry(self.target.geometry())

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Resize, QEvent.Move):
            self.finish()
        return False

    def _move(self, progress):
        rect = self.target.geometry()
        delta = rect.center().y() - self.origin
        stretch = round(min(6, abs(delta) * 0.05) * sin(pi * progress))
        rect.translate(0, round(delta * (progress - 1)))
        self.setGeometry(rect.adjusted(0, -stretch, 0, stretch))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#301e2d"))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        p.setBrush(QColor("#ec95b4"))
        p.drawRoundedRect(QRectF(0, 4, 3, self.height() - 8), 1.5, 1.5)
        p.end()


class MotionLabel(QLabel):
    """Keep the real, selectable heading in place while its text appears."""

    def __init__(self, text, name):
        super().__init__(text)
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.reveal = tween(self, 215, self._step, self.update)

    def setText(self, text):
        if text == self.text():
            return
        super().setText(text)
        self.reveal.stop()
        if enabled(self):
            self.reveal.start()

    def _step(self, progress):
        self.update()

    def paintEvent(self, event):
        if not enabled(self) or self.reveal.state() == QVariantAnimation.Stopped:
            return super().paintEvent(event)
        progress = self.reveal.currentValue()
        p = QPainter(self)
        p.setPen(self.palette().windowText().color())
        p.setOpacity(0.18 + 0.82 * progress)
        p.translate(0, 6 * (1 - progress))
        p.drawText(self.contentsRect(), self.alignment(), self.text())
        p.end()


class MotionButton(QPushButton):
    """A short rose highlight on hover and a ripple at the point of contact."""

    ripple = None
    glow = None

    def _step(self, progress):
        self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        if enabled(self):
            if self.glow is None:
                self.glow = tween(self, 160, self._step)
            self.glow.setDirection(QVariantAnimation.Forward)
            self.glow.start()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.glow is not None and enabled(self):
            self.glow.setDirection(QVariantAnimation.Backward)
            self.glow.start()

    def mousePressEvent(self, event):
        if enabled(self) and event.button() == Qt.LeftButton:
            if self.ripple is None:
                self.ripple = tween(self, 340, self._step)
            self.origin = event.position()
            self.ripple.stop()
            self.ripple.start()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not enabled(self) or not self.isEnabled():
            return
        intensity = self.glow.currentValue() if self.glow else 0
        pressed = self.ripple and self.ripple.state() == QVariantAnimation.Running
        if not intensity and not pressed:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        shape = QPainterPath()
        radius = 8 if self.objectName() == "nav" else 10
        shape.addRoundedRect(
            QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius
        )
        if intensity:
            p.setPen(QPen(QColor(255, 164, 198, round(75 * intensity)), 1))
            p.setBrush(QColor(255, 133, 180, round(12 * intensity)))
            p.drawPath(shape)
        if pressed:
            f = self.ripple.currentValue()
            p.setClipPath(shape)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 190, 214, round(73 * (1 - f))))
            r = hypot(self.width(), self.height()) * f
            p.drawEllipse(self.origin, r, r)
        p.end()


class CommandLine(QLineEdit):
    """Trace the focus accent without moving the caret or changing the layout."""

    def __init__(self):
        super().__init__()
        self.focus = tween(self, 280, self._step, self.update)

    def _step(self, progress):
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if enabled(self):
            self.focus.stop()
            self.focus.start()

    def paintEvent(self, event):
        super().paintEvent(event)
        if (
            not self.hasFocus()
            or not enabled(self)
            or self.focus.state() == QVariantAnimation.Stopped
        ):
            return
        t = self.focus.currentValue()
        center = self.width() / 2
        span = (center - 12) * t
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(247, 151, 186, round((1 - t) * 240)), 2))
        p.drawLine(
            round(center - span),
            self.height() - 1,
            round(center + span),
            self.height() - 1,
        )
        p.end()
