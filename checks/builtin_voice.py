"""Drive a real first-run spoken reply with a synthetic audio sink, without network."""

import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np


def verify(app, window):
    if not window.speak_option.isChecked() or not window.voice.has_builtin(full=True):
        raise RuntimeError("No verified built-in Russian voice on first run")
    blocks = []
    sink = MagicMock()
    sink.__enter__.return_value.write.side_effect = lambda block: blocks.append(
        block.copy()
    )
    sd = SimpleNamespace(
        query_devices=lambda *_: {"default_samplerate": 48000},
        OutputStream=lambda **_: sink,
    )
    with (
        patch.dict(sys.modules, sounddevice=sd),
        patch("socket.socket.connect", side_effect=OSError("offline")) as connect,
        patch("socket.getaddrinfo", side_effect=OSError("offline")) as dns,
    ):
        window.entry.setText("Привет")
        window.send()
        end = time.monotonic() + 90
        while window.busy or window.voice.playing.is_set() or not blocks:
            if time.monotonic() > end or "Синтез" in window.notice.text():
                raise RuntimeError("No offline greeting: " + window.notice.text())
            app.processEvents()
            time.sleep(0.01)
        samples = np.concatenate(blocks)
        if (
            connect.called
            or dns.called
            or len(samples) < 4800
            or not np.isfinite(samples).all()
            or np.max(np.abs(samples)) < 0.01
            or window.microphone != "off"
            or window.engine.ai.model is not None
            or "Палач" not in window.reply.text()
        ):
            raise RuntimeError("Invalid offline Russian speech test")
    return len(samples)
