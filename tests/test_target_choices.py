"""Application identity, ambiguity and confirmation without touching Windows."""

from dataclasses import replace
from unittest.mock import Mock

import pytest

from aki import catalog, discord_speech, windows
from aki import window_actions as wa
from aki.assistant import create
from aki.command_speech import Proposal, review
from aki.storage import Store

A = wa.Target(1, 115, "Личный чат", "discord", "Chrome_WidgetWin_1")
B = wa.Target(2, 115, "Домой", "discord", "Chrome_WidgetWin_1")
FAKE = wa.Target(3, 117, "Discord", "chrome", "Chrome_WidgetWin_1")


@pytest.fixture
def engine(tmp_path, monkeypatch):
    e = create(Store(tmp_path), confirm=Mock(return_value=True))
    e.ai = lambda _: pytest.fail("No AI")
    monkeypatch.setattr(
        windows, "scan", lambda: {"steam": "Steam.lnk", "discord": "Discord.lnk"}
    )
    monkeypatch.setattr(e.catalog, "launch", Mock(return_value="OK"))
    monkeypatch.setattr(wa, "visible", lambda: [A, FAKE, B])
    monkeypatch.setattr(wa, "activate", Mock())
    yield e
    e.db.close()


@pytest.mark.parametrize("hint,app", [("с тим", "steam"), ("диска рта", "discord")])
def test_uncertain_voice_names_require_choice(engine, hint, app):
    query = "открой " + hint
    assert "не найдена" in engine.run(query, "local")
    assert app in engine.run(query, "voice")
    engine.catalog.launch.assert_not_called()
    assert engine.run("выбери номер один", "voice") == "OK"
    assert engine.catalog.launch.call_args.args[0].label == app


def test_multiple_windows_require_choice_then_confirmation(engine, monkeypatch):
    answer = engine.run("переключись на дисконт", "voice")
    assert "несколько" in answer and "2. discord" in answer and "chrome" not in answer
    assert A.title not in answer and B.title not in answer
    engine.confirm.assert_not_called()
    wa.activate.assert_not_called()
    monkeypatch.setattr(wa, "visible", lambda: [B, A])
    assert "Окно выбрано" in engine.run("выбери номер два", "voice")
    assert engine.confirm.call_args.args[0] == 2
    assert "discord • Домой" in engine.confirm.call_args.args[1]
    assert "Нет активного" in engine.run("выбери номер два", "voice")
    wa.activate.assert_called_once_with(B)
    engine.catalog.launch.assert_not_called()


@pytest.mark.parametrize(
    "failure", ["deny", "source", "expired", "missing", "changed", "nested", "stop"]
)
def test_choice_cannot_bypass_revalidation(engine, monkeypatch, failure):
    assert "несколько" in engine.run("переключись на дискорд", "voice")
    if failure == "deny":
        engine.confirm.return_value = False
    elif failure == "expired":
        monkeypatch.setattr(catalog, "monotonic", lambda: 1e20)
    elif failure == "missing":
        monkeypatch.setattr(wa, "visible", lambda: [A])
    elif failure == "changed":
        engine.confirm.side_effect = lambda *_: (
            monkeypatch.setattr(wa, "visible", lambda: [A, replace(B, pid=33)]) or True
        )
    elif failure == "stop":
        engine.confirm.side_effect = lambda *_: engine.cancel.set() or True
    result = engine.single(
        "выбери второй",
        "local" if failure == "source" else "voice",
        int(failure == "nested"),
    )
    assert "Не удалось" not in result
    wa.activate.assert_not_called()
    engine.catalog.launch.assert_not_called()


@pytest.mark.parametrize(
    "first,second",
    [
        ("открой дискорд", "открой Steam"),
        ("открой дискорд", "открой диспетчер задач"),
        ("переключись на Steam", "переключись на Discord"),
        ("переключись на дисконт", "переключись на Steam"),
        ("открой с тим", "открой Discord"),
    ],
)
def test_second_reading_must_not_change_known_target(engine, first, second):
    assert (
        review(
            engine,
            first,
            uncertain=True,
            named=True,
            read=lambda: "Аки, " + second,
            step=Mock(),
        )
        is None
    )


def test_steam_suggestion_never_autoruns(engine):
    proposal = review(
        engine,
        "открой с тим",
        uncertain=False,
        named=True,
        read=lambda: "Аки, открой Steam",
        step=Mock(),
    )
    assert proposal == Proposal("открой Steam", "app")
    engine.catalog.launch.assert_not_called()


def test_recheck_rejects_overlap_with_verb(monkeypatch):
    words = [
        {"word": "открой", "start": 0.0, "end": 0.5, "conf": 1.0},
        {"word": "дисконт", "start": 0.1, "end": 0.95, "conf": 1.0},
    ]
    monkeypatch.setattr(discord_speech, "_match", Mock(return_value=True))
    assert not discord_speech.discord_command(
        None, {"text": "открой дисконт", "result": words}, bytes(32000)
    )
    discord_speech._match.assert_not_called()


def test_name_then_number_in_main_window(tmp_path, qtbot, monkeypatch):
    import numpy as np

    from aki.ui import Window

    db = Store(tmp_path)
    db.set("speak", False)
    w = Window(db, boot=False)
    qtbot.addWidget(w)
    w.show()
    speaker = np.eye(256, dtype="f")[0]
    monkeypatch.setattr(w.profile, "load", lambda: speaker)
    monkeypatch.setattr(w.engine, "confirm", Mock(return_value=True))
    monkeypatch.setattr(wa, "visible", lambda: [A, FAKE, B])
    monkeypatch.setattr(wa, "activate", Mock())
    w.engine.ai = Mock()

    def say(text):
        turn = w.turn
        w.heard(
            "continuous",
            None,
            {
                "text": text,
                "result": [{"word": word, "conf": 1.0} for word in text.split()],
                "spk": speaker.copy(),
                "spk_frames": 125,
            },
        )
        qtbot.waitUntil(lambda: w.turn > turn and not w.busy)
        return w.reply.text()

    try:
        assert "несколько" in say("аки переключись на дисконт")
        wa.activate.assert_not_called()
        assert "Окно выбрано" in say("аки выбери номер два")
        wa.activate.assert_called_once_with(B)
        w.engine.confirm.assert_called_once()
        w.engine.ai.assert_not_called()
    finally:
        w.quit()
        db.close()
