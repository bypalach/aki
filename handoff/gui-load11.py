"""AKI 0.1.3 interactive loop check. Run from the source tree with PYTHONPATH=."""

import os, sys, time, statistics, psutil
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest.mock import Mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from aki.art import STYLE
from aki.storage import Store
from aki.ui import Window

app = QApplication([])
app.setStyle("Fusion")
app.setStyleSheet(STYLE)
process = psutil.Process()


def rss():
    return round(process.memory_info().rss / 1048576, 1)


with TemporaryDirectory() as tmp, closing(Store(tmp)) as db:
    w = Window(db, boot=False)
    w.engine.confirm = lambda *_: False
    w.engine.desktop = Mock()
    w.show()
    w.navigate(1)
    w.voice.speak = Mock()
    app.processEvents()
    stamps = []
    timer = QTimer()
    timer.timeout.connect(lambda: stamps.append(time.monotonic()))
    timer.start(20)
    delays = []
    print("Platform", sys.platform, "RSS start MiB", rss(), flush=True)
    commands = [
        ("Посчитай 6*7", "42"),
        ("Аки, который час?", ":"),
        ("Слушай, Аки, переведи пять километров в метры", "5000"),
        ("Эй, Аки, какая сегодня дата?", "."),
        ("Аки посчитай двадцать два плюс три", "25"),
    ]
    start = time.monotonic()
    for n in range(300):
        text, expected = commands[n % len(commands)]
        before = time.monotonic()
        w.entry.setText(text)
        w.send()
        while w.busy:
            app.processEvents()
            if time.monotonic() - before > 8:
                raise TimeoutError(n)
            time.sleep(0.002)
        answer = w.reply.text()
        assert expected in answer, (n, answer)
        delays.append((time.monotonic() - before) * 1000)
        if not (n + 1) % 100:
            print("completed", n + 1, "RSS MiB", rss(), flush=True)
    timer.stop()
    print("elapsed seconds", round(time.monotonic() - start, 2))
    assert len(stamps) > 3
    print(
        "timer callbacks",
        len(stamps),
        "max interval ms",
        round(max(b - a for a, b in zip(stamps, stamps[1:])) * 1000, 1),
    )
    print(
        "median ms",
        round(statistics.median(delays), 1),
        "p95 ms",
        round(sorted(delays)[284], 1),
    )
    print("dialog answers", w.dialog.toPlainText().count("AKI   •"))
    assert len(db.rows("event")) == 300
    assert w.engine.ai.model is None
    assert not w.engine.desktop.mock_calls
    assert not w.voice.speak.called
    assert w.microphone == "off"
    w.hide()
    w.floating.close()
    app.processEvents()
    print("PASS 300 commands, no desktop actions, no LLM load or audio")
