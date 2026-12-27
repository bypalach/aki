"""Motion should decorate navigation and speech without delaying either."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt, QVariantAnimation

from aki.art import STYLE, Envelope
from aki.hardware import MODES
from aki.storage import Store
from aki.ui import PAGES, Window


@pytest.fixture
def window(qtbot, tmp_path, qapp):
    if qapp.styleSheet() != STYLE:
        qapp.setStyleSheet(STYLE)
    w = Window(Store(tmp_path), boot=False)
    qtbot.addWidget(w)
    w.show()
    qapp.processEvents()
    yield w
    w.floating.hide()
    w.hide()


def test_transitions_are_interruptible_and_leave_live_controls(window, qapp, qtbot):
    w = window
    w.entry.setText("Черновик")
    qtbot.mouseClick(w.nav[1], Qt.LeftButton)
    assert w.stack.currentIndex() == 1 and w.heading.text() == PAGES[1]
    assert w.stack.cover.isVisible() and w.stack.cover.image is not None
    assert w.stack.cover.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert w.nav[1].ripple is not None
    for page in (4, 9, 6, 2, 1, 0):
        w.navigate(page)
        qapp.processEvents()
        w.stack.slide.setCurrentTime(57)
        w.rail_light.slide.setCurrentTime(119)
        assert w.stack.currentIndex() == page
        assert w.stack.currentWidget().y() * w.stack.cover.direction > 0
        assert not w.grab().isNull()
    qtbot.waitUntil(lambda: w.stack.cover.isHidden(), timeout=2000)
    assert w.stack.cover.image is None
    assert w.stack.currentWidget().pos() == QPoint()
    assert w.rail_light.geometry() == w.nav[0].geometry()
    assert w.entry.text() == "Черновик" and w.controls.isVisible()
    w.navigate(0)
    assert w.stack.cover.isHidden()


def test_skip_animation_when_hidden_or_disabled(window, qapp):
    w = window
    w.navigate(5)
    w.hide()
    assert w.stack.cover.image is None
    w.navigate(2)
    assert not w.stack.cover.image
    w.show()
    w.navigate(1)
    w.db.set("anim", False)
    w.animations()
    w.toggle_widget()
    w.event_received("speech", "Ответ")
    w.playback_levels(w.voice.epoch, time.monotonic(), [1] * 32)
    assert not w.core.envelope.frames
    assert all(not view.timer.isActive() for view in (w.bars, w.core, w.floating))
    assert w.stack.slide.state() == QVariantAnimation.Stopped
    assert w.stack.cover.image is None and w.stack.currentWidget().pos() == QPoint()
    w.resize(740, 470)
    w.navigate(12)
    qapp.processEvents()
    assert w.rail_light.geometry() == w.nav[12].geometry()
    assert w.rail_light.slide.state() == QVariantAnimation.Stopped
    w.navigate(0)
    assert w.core.grab().toImage() == w.core.grab().toImage()
    w.db.set("anim", True)
    w.db.set("mode", MODES[0])
    w.animations()
    assert w.core.timer.interval() == 100
    w.navigate(1)
    assert w.stack.cover.isHidden()
    w.db.set("mode", MODES[2])
    w.animations()
    w.navigate(0)
    assert w.core.timer.isActive() and w.core.timer.interval() == 16
    assert not w.bars.timer.isActive()


def test_envelope_respects_output_time_decay_and_memory_bound():
    signal = Envelope()
    signal.feed(10.08, [0.9] * 3 + [0.5] * 5 + [0.2] * 24)
    assert signal.sample(10) == (0, 0, 0)
    low, mid, high = signal.sample(10.09)
    assert low > mid > high > 0
    assert signal.sample(10.09) == (low, mid, high)
    # No new callback between phrases. Do not leave the last peak on screen.
    for i in range(1, 31):
        signal.sample(10.09 + i / 50)
    assert max(signal.bands) < 0.01
    for i in range(200):
        signal.feed(11 + i / 100, [5] * 32)
    assert len(signal.frames) == 64
    assert max(signal.sample(13)) <= 1
    signal.reset()
    assert signal.sample(14) == (0, 0, 0)


def test_input_does_not_overwrite_tts_or_restart_after_stop(window):
    w = window
    w.event_received("mic", "continuous")
    w.levels([0.6] * 32)
    assert w.core.envelope.frames
    w.event_received("speech", "Синтез")
    assert not w.core.envelope.frames
    w.event_received("speech", "Ответ")
    w.levels([0.9] * 32)
    assert not w.core.envelope.frames
    w.event_received("mic", "off")
    assert w.state_text.text() == "Говорю" and w.core.state == "Ответ"
    stamp = time.monotonic()
    ticket = w.voice.epoch
    w.playback_levels(ticket, stamp, [0.72] * 32)
    assert w.core.envelope is w.floating.envelope is w.bars.envelope
    assert max(w.core.envelope.sample(stamp + 0.04)) > 0.25
    w.navigate(1)
    assert w.bars.timer.isActive() and not w.core.timer.isActive()
    w.stop_work()
    assert w.bars.isHidden() and not w.bars.timer.isActive()
    assert w.core.state == "Ожидание"
    w.set_state("Обработка")
    w.event_received("speech", "Ожидание")
    assert w.core.state == "Обработка"
    w.event_received("speech", "Ответ")
    w.playback_levels(ticket, stamp, [1] * 32)
    assert not w.core.envelope.frames


def test_real_output_path_schedules_stereo_bands_without_input(
    window, monkeypatch, qtbot
):
    import threading
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import numpy as np

    w = window
    stream = MagicMock()
    sink = stream.__enter__.return_value
    sink.latency = 0.08
    gate = threading.Event()
    writes = []

    def write(block):
        assert block.shape == (768, 2)
        writes.append(time.monotonic())
        if len(writes) == 2:
            gate.wait(3)

    sink.write.side_effect = write
    driver = SimpleNamespace(
        query_devices=lambda *_: {"default_samplerate": 48000},
        OutputStream=MagicMock(side_effect=[OSError("stereo only"), stream]),
    )
    monkeypatch.setattr("aki.voice.output_driver", lambda: driver)
    w.voice.render = lambda _: np.sin(np.arange(1536, dtype="f") * 0.1)
    w.db.set("pause", 0)
    output = []
    w.bus.output.connect(lambda ticket, due, bars: output.append((due, bars)))
    w.voice.speak("Привет")
    try:
        qtbot.waitUntil(lambda: bool(output) and w.core.state == "Ответ", timeout=2500)
        due, levels = output[0]
        assert due >= writes[0] + 0.06
        assert max(levels) > 0.2 and w.core.state == "Ответ"
        assert w.microphone == "off"
    finally:
        gate.set()
    qtbot.waitUntil(lambda: w.core.state == "Ожидание")
    assert not w.core.envelope.frames and not w.voice.playing.is_set()


@pytest.mark.parametrize("mode", [MODES[0], "Игровой", "fullscreen"])
def test_quiet_ribbon_keeps_microphone_and_wake_status(window, qapp, mode):
    w = window
    if mode == "fullscreen":
        w.health((0, 100, True))
    else:
        w.db.set("mode", mode)
        w.animations()
    assert not w.core.timer.isActive()
    w.event_received("mic", "starting")
    w.event_received("mic", "continuous")
    w.toggle_widget()
    w.navigate(1)
    w.navigate(0)
    qapp.processEvents()
    assert not w.core.timer.isActive() and not w.floating.timer.isActive()
    assert not w.voice.visualize_input
    assert w.mic_light.active and w.floating.mic == "continuous"
    assert w.state_text.text() == "Ожидаю обращения"
    w.voice_step("WAKE_CANDIDATE")
    assert w.state_text.text() == "Проверяю имя"
    w.voice_step("NAME")
    w.set_state("Ожидание")
    assert w.state_text.text() == "Имя обнаружено"
    w.event_received("speech", "Ответ")
    assert w.core.timer.isActive() and w.floating.timer.isActive()
    w.event_received("speech", "Ожидание")
    assert not w.core.timer.isActive()
    w.event_received("mic", "off")
    w.event_received("mic", "starting")
    w.event_received("mic", "once")
    assert w.core.timer.isActive() and w.voice.visualize_input
    assert w.state_text.text() == "Слушаю"
    w.event_received("mic", "off")
    if mode == "fullscreen":
        w.health((0, 100, False))
    else:
        w.db.set("mode", MODES[1])
        w.animations()
    assert w.core.timer.isActive() and w.db.get("anim", True)


def test_game_exit_respects_disabled_animations(window):
    w = window
    w.db.set("anim", False)
    w.animations()
    w.health((0, 100, True))
    w.health((0, 100, False))
    w.event_received("mic", "once")
    w.event_received("speech", "Ответ")
    assert not w.voice.visualize_input and not w.core.timer.isActive()
