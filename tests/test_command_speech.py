"""Second decoding never supplies identity, activation or authority to act."""

import os
import threading
from unittest.mock import Mock

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from aki.command_speech import Proposal, review
from aki.storage import Store
from aki.ui import Window

AUDIO = np.ones(16000, dtype="f") * 0.1
OWNER = np.eye(256, dtype="f")
AMBIGUOUS = "аки открой настройки его себе"


def phrase(text=AMBIGUOUS, confidence=1.0, speaker=0):
    return dict(
        text=text,
        result=[dict(word=text, conf=confidence)],
        spk=OWNER[speaker],
        spk_frames=130,
    )


@pytest.fixture
def window(tmp_path, qtbot):
    db = Store(tmp_path)
    db.set("speak", False)
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.show()
    w.profile.path.touch()
    w.profile.load = Mock(return_value=OWNER[0])
    w.transcripts.rec.text = Mock(return_value="Аки, открой настройки USB.")
    w.engine.ai.load = Mock(side_effect=AssertionError("No Qwen"))
    w.submit = Mock()
    assert not w.command_giga.isChecked()
    w.command_giga.click()
    assert db.get("command_giga") is True
    yield w
    w.voice.mute()
    w.dismiss_offer()
    w.engine.ai.load.assert_not_called()
    w.hide()


@pytest.mark.parametrize(
    "text",
    [
        "который час",
        "открой дискорд",
        "открой ютуб",
        "открой яндекс",
        "открой диспетчер задач",
        "открой блокнот",
        "переключись на дискорд",
        "усни",
        "замолчи",
        "отключи микрофон",
    ],
)
def test_clear_commands_never_load_giga(window, qtbot, text):
    window.heard("continuous", AUDIO, phrase("аки " + text))
    qtbot.waitUntil(lambda: window.submit.called)
    window.submit.assert_called_once_with(text, "voice")
    window.transcripts.rec.text.assert_not_called()


@pytest.mark.parametrize(
    "text,confidence,speaker,code",
    [
        ("открой настройки его себе", 1.0, 0, "NO_NAME"),
        ("аки", 0.3, 0, "UNCLEAR"),
        (AMBIGUOUS, 0.3, 1, "MISMATCH"),
        (AMBIGUOUS, 1.0, 1, "MISMATCH"),
        ("аки", 1.0, 0, "WAIT"),
    ],
)
def test_never_retries_rejected_speaker_or_wake(
    window, qtbot, text, confidence, speaker, code
):
    window.heard("continuous", AUDIO, phrase(text, confidence, speaker))
    qtbot.waitUntil(lambda: window.last_voice_step == code)
    window.transcripts.rec.text.assert_not_called()
    window.submit.assert_not_called()


@pytest.mark.parametrize(
    "command",
    [
        "не открывай дискорд",
        "закрой окно",
        "открой календарь и открой сайт",
        "открой файл заметки",
        "найди настройки",
        "напиши привет",
        "удали файл",
        "пароль 123",
        "запомни мой адрес",
        "отправь сообщение",
        "выключи компьютер",
        "открой эту папку потом открой настройки",
    ],
)
def test_no_second_pass_for_payloads_or_negation(window, command):
    read = Mock()
    assert (
        review(
            window.engine, command, uncertain=True, named=False, read=read, step=Mock()
        )
        is None
    )
    read.assert_not_called()


@pytest.mark.parametrize(
    "candidate",
    [
        "Открой настройки USB",
        "Аки, Аки, открой настройки USB",
        "Аки, не открывай Bluetooth",
        "Аки, открой настройки USB и открой браузер",
        "Аки, выключи компьютер",
        "Аки, открой powershell",
        "Аки, открой незнакомое",
        "Аки, сделай громкость 60",
        "Аки, открой настройки USB. Открой браузер.",
    ],
)
def test_reject_changed_scope_or_missing_name(window, candidate):
    assert (
        review(
            window.engine,
            "открой настройки его себе",
            uncertain=False,
            named=True,
            read=lambda: candidate,
            step=Mock(),
        )
        is None
    )


def test_different_numbers_do_not_make_a_proposal(window):
    def check(repeat):
        return review(
            window.engine,
            "громкость сорок",
            uncertain=True,
            named=True,
            read=lambda: "Аки, громкость " + repeat,
            step=Mock(),
        )

    assert check("40") == Proposal("громкость 40", "volume")
    assert check("60") is None


@pytest.mark.parametrize("mode", ["once", "followup", "continuous"])
def test_yes_reenters_regular_voice_path_after_owner_gate(window, qtbot, mode):
    main = threading.get_ident()

    def decode(x, *, cancel):
        assert threading.get_ident() != main
        assert x is AUDIO and cancel is window.voice.cancel
        return ("Аки, " if mode == "continuous" else "") + "открой настройки USB."

    window.transcripts.rec.text.side_effect = decode
    window.heard(
        mode, AUDIO, phrase(AMBIGUOUS if mode == "continuous" else AMBIGUOUS[4:])
    )
    qtbot.waitUntil(lambda: window.voice_offer is not None)
    window.profile.load.assert_called_once()
    window.submit.assert_not_called()
    box = window.voice_offer
    assert box.defaultButton() is box.button(QMessageBox.No)
    assert "USB" in box.text()
    qtbot.mouseClick(box.button(QMessageBox.Yes), Qt.LeftButton)
    window.submit.assert_called_once_with("открой настройки USB", "voice")
    assert window.voice_offer is None


@pytest.mark.parametrize(
    "outcome", ["reject", "stop", "mute", "disable", "epoch", "sleep"]
)
def test_pending_proposal_can_be_cancelled(window, qtbot, outcome):
    window.heard("continuous", AUDIO, phrase())
    qtbot.waitUntil(lambda: window.voice_offer is not None)
    if outcome == "reject":
        qtbot.mouseClick(window.voice_offer.button(QMessageBox.No), Qt.LeftButton)
    elif outcome == "stop":
        window.stop_work()
    elif outcome == "mute":
        window.hard_mute()
    elif outcome == "disable":
        window.command_giga.click()
    else:
        if outcome == "epoch":
            window.voice.stop()
        else:
            window.engine.sleeping = True
        qtbot.mouseClick(window.voice_offer.button(QMessageBox.Yes), Qt.LeftButton)
    qtbot.waitUntil(lambda: window.voice_offer is None)
    window.submit.assert_not_called()


def test_low_confidence_can_only_be_accepted_by_click(window, qtbot):
    window.transcripts.rec.text.return_value = "Аки, переключись на Discord."
    window.heard("continuous", AUDIO, phrase("аки переключись на ди с карты", 0.4))
    qtbot.waitUntil(lambda: window.voice_offer is not None)
    window.submit.assert_not_called()
    qtbot.mouseClick(window.voice_offer.button(QMessageBox.Yes), Qt.LeftButton)
    window.submit.assert_called_once_with("переключись на Discord", "voice")


@pytest.mark.parametrize("confident", [False, True])
def test_missing_model_preserves_vosk_policy(window, qtbot, confident):
    window.transcripts.rec.text.side_effect = ValueError("private/path")
    window.heard("continuous", AUDIO, phrase(confidence=1.0 if confident else 0.3))
    if confident:
        qtbot.waitUntil(lambda: window.submit.called)
        window.submit.assert_called_once_with(AMBIGUOUS[4:], "voice")
    else:
        qtbot.waitUntil(lambda: window.last_voice_step == "UNCLEAR")
        window.submit.assert_not_called()
    assert not window.voice_offer
    assert "private/path" not in str(window.db.rows("diagnostic"))


def test_stop_cancels_queued_voice_dispatch_even_with_giga_disabled(window, qtbot):
    window.command_giga.click()
    t = threading.Thread(target=window.heard, args=("continuous", AUDIO, phrase()))
    t.start()
    t.join(2)
    assert not t.is_alive()
    window.stop_work()
    qtbot.wait(30)
    window.submit.assert_not_called()
    window.transcripts.rec.text.assert_not_called()


def test_stop_during_decoder_load_invalidates_proposal(window, qtbot):
    entered = threading.Event()
    release = threading.Event()
    done = threading.Event()

    def decode(*a, **kw):
        entered.set()
        release.wait(3)
        done.set()
        return "Аки, открой настройки USB."

    window.transcripts.rec.text.side_effect = decode
    window.heard("continuous", AUDIO, phrase())
    qtbot.waitUntil(entered.is_set)
    window.stop_work()
    release.set()
    qtbot.waitUntil(done.is_set)
    qtbot.wait(30)
    assert window.voice_offer is None
    window.submit.assert_not_called()


def test_interrupt_only_stops_speech_after_owner_check(window):
    epoch = window.voice.epoch
    window.heard("interrupt", AUDIO, phrase("аки замолчи", speaker=1))
    window.heard("interrupt", AUDIO, phrase("аки открой дискорд"))
    assert window.voice.epoch == epoch
    window.heard("interrupt", AUDIO, phrase("аки замолчи"))
    assert window.voice.epoch == epoch + 1
    window.submit.assert_not_called()
    window.transcripts.rec.text.assert_not_called()


def test_native_review_can_drain_without_tearing_down_runtime(window, qtbot):
    ready = threading.Event()
    release = threading.Event()
    workers = []

    def load(*args, **kwargs):
        workers.append(threading.current_thread())
        ready.set()
        assert release.wait(5)
        return "Аки, открой настройки USB."

    window.transcripts.rec.text.side_effect = load
    try:
        window.heard("continuous", AUDIO, phrase())
        qtbot.waitUntil(ready.is_set, timeout=2500)
        assert not workers[0].daemon
        window.hard_mute()
        assert window.voice.cancel.is_set()
    finally:
        release.set()
    workers[0].join(3)
    assert not workers[0].is_alive()
    qtbot.wait(20)
    window.submit.assert_not_called()
    assert not window.voice_offer


def test_expired_review_cannot_dispatch_original_or_offer(window, monkeypatch, qtbot):
    monkeypatch.setattr("aki.ui.REQUEST_SECONDS", 0)
    window.heard("continuous", AUDIO, phrase())
    qtbot.waitUntil(lambda: window.last_voice_step == "ASR_TIMEOUT", timeout=2500)
    assert not window.voice_offer
    window.submit.assert_not_called()


@pytest.mark.parametrize("response", ["", "Аки, открой настройки USB."])
def test_review_shares_first_decoder_deadline(window, monkeypatch, qtbot, response):
    # The first pass took 12 s. The second pass alone fits in 18 s, together
    # they do not. Neither the old command nor an alternative can be sent.
    now = 112
    monkeypatch.setattr("aki.ui.time", Mock(monotonic=lambda: now))

    def read(*args, **kwargs):
        nonlocal now
        now += 12
        return response

    window.transcripts.rec.text.side_effect = read
    window.heard("continuous", AUDIO, dict(phrase(), request_deadline=118))
    qtbot.waitUntil(lambda: window.last_voice_step == "ASR_TIMEOUT", timeout=2500)
    window.transcripts.rec.text.assert_called_once()
    window.submit.assert_not_called()
    assert window.voice_offer is None


def test_expired_acoustic_offer_is_not_shown(window, qtbot):
    result = dict(phrase("аки который час"), confirm_only=True, request_deadline=0)
    window.heard("continuous", AUDIO, result)
    qtbot.waitUntil(lambda: window.last_voice_step == "ASR_TIMEOUT", timeout=2500)
    window.submit.assert_not_called()
    assert window.voice_offer is None
