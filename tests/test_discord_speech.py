"""A grammar recheck must never guess Discord from transcript alone."""

from copy import deepcopy
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from aki import discord_speech as ds


def result(text, confidence=1.0):
    return {
        "text": text,
        "spk": [0.5],
        "result": [
            {"word": word, "start": 0.2 * i, "end": 0.2 * (i + 1), "conf": confidence}
            for i, word in enumerate(text.split())
        ],
    }


PCM = b"\0\0" * 32000


@pytest.mark.parametrize(
    ("prefix", "action", "target"),
    [
        ("аки ", "открой", "дисконт"),
        ("слушай аки ", "запусти", "де с карты"),
        ("", "переключись на", "ди с карты"),
    ],
)
def test_recheck_preserves_raw_asr_and_authorization_data(
    monkeypatch, prefix, action, target
):
    head = prefix + action + " "
    original = result(head + target)
    snapshot = deepcopy(original)
    full = Mock()
    full.FinalResult.return_value = json.dumps(result(head + "дис корд"))
    name = Mock()
    name.FinalResult.return_value = json.dumps(result("дис корд"))
    factory = Mock(side_effect=[full, name])
    monkeypatch.setitem(sys.modules, "vosk", SimpleNamespace(KaldiRecognizer=factory))
    assert ds.discord_command(None, original, PCM) == action + " дискорд"
    assert original == snapshot
    full.AcceptWaveform.assert_called_once_with(PCM)
    start = len(head.split()) * 6400
    end = start + len(target.split()) * 6400
    name.AcceptWaveform.assert_called_once_with(PCM[start:end])
    for call, stem in zip(factory.call_args_list, (head, "")):
        grammar = json.loads(call.args[2])
        assert "[unk]" in grammar and "не" in grammar
        assert stem + "дисконт" in grammar and stem + "дис корд" in grammar


@pytest.mark.parametrize(
    "text",
    [
        "открой диск",
        "открой карты",
        "аки перейди в окно с",
        "аки не перейди в окно дисконт",
        "переключись в дисконт и усни",
        "открой дискорд",
        "дисконт",
        "не открывай дисконт",
        "аки не открой дисконт",
        "поищи открой дисконт",
        "открой дисконт и усни",
        "аки выключи дисконт",
        "напечатай открой дисконт",
        "открой дисконт потом",
    ],
)
def test_no_recheck_outside_single_direct_request(monkeypatch, text):
    match = Mock(return_value=True)
    monkeypatch.setattr(ds, "_match", match)
    assert ds.discord_command(None, result(text), PCM) == ""
    match.assert_not_called()


def test_low_confidence_and_invalid_timestamps_fail_closed(monkeypatch):
    match = Mock(return_value=True)
    monkeypatch.setattr(ds, "_match", match)
    assert ds.discord_command(None, result("открой дисконт", 0.46), PCM) == ""
    value = result("открой дисконт")
    assert ds.discord_command(None, value, PCM[:50]) == ""
    value["result"][-1]["word"] = "не"
    assert ds.discord_command(None, value, PCM) == ""
    match.assert_not_called()


@pytest.mark.parametrize(
    ("second", "confidence"),
    [("дисконт", 1.0), ("[unk]", 1.0), ("дис корд", 0.87)],
)
def test_disagreement_keeps_original_for_clarification(monkeypatch, second, confidence):
    recognizer = Mock()
    recognizer.FinalResult.side_effect = [
        json.dumps(result("открой дис корд")),
        json.dumps(result(second, confidence)),
    ]
    monkeypatch.setitem(
        sys.modules,
        "vosk",
        SimpleNamespace(KaldiRecognizer=Mock(return_value=recognizer)),
    )
    assert ds.discord_command(None, result("открой дисконт"), PCM) == ""


def test_optional_backend_failure_does_not_swallow_first_pass(monkeypatch):
    monkeypatch.setattr(ds, "_match", Mock(side_effect=Exception("decoder error")))
    assert ds.discord_command(None, result("открой дисконт"), PCM) == ""


def test_recheck_cannot_activate_or_bypass_speaker_and_keeps_original_journal(
    qtbot, tmp_path, monkeypatch
):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from aki.ui import Window
    from aki.storage import Store

    db = Store(tmp_path)
    db.set("voice_log", True)
    window = Window(db, boot=False)
    qtbot.addWidget(window)
    try:
        submit = Mock()
        monkeypatch.setattr(window, "submit", submit)
        vectors = np.eye(256, dtype="f")
        monkeypatch.setattr(window.profile, "load", lambda noisy=False: vectors[0])
        decoder = Mock()
        monkeypatch.setattr(window.voice.rec, "decoder", lambda legacy: decoder)
        monkeypatch.setattr(ds, "_match", lambda *args: True)
        for phrase, speaker in (
            ("открой дисконт", 0),
            ("аки открой дисконт", 1),
            ("аки открой дисконт", 0),
        ):
            decoder.FinalResult.return_value = json.dumps(result(phrase))
            first = window.voice.rec.decode(np.zeros(32000), identify=False)
            assert first["discord_command"] == "открой дискорд"
            assert first["text"] == phrase
            first.update(spk=vectors[speaker], spk_frames=130)
            window.heard("continuous", None, first)
            if speaker or not phrase.startswith("аки"):
                submit.assert_not_called()
                assert not any("Речь · " in row[1] for row in db.rows("event"))
        qtbot.waitUntil(lambda: submit.called)
        submit.assert_called_once_with("открой дискорд", "voice")
        speech = [row[1] for row in db.rows("event") if "Речь · " in row[1]]
        assert speech == ["Речь · команда · «аки открой дисконт»"]
        # Dictation uses the unmodified result with no recheck whatsoever.
        assert "discord_command" not in window.voice.rec.decode(
            np.zeros(32000), identify=False, check_name=False
        )
    finally:
        window.quit()
        db.close()


@pytest.mark.parametrize("votes", [(True, True), (False,), (True, False)])
@pytest.mark.parametrize(
    "action", ["переключись на", "перейди в окно", "переключись в"]
)
def test_named_switch_needs_both_verb_with_target_and_isolated_app(
    monkeypatch, votes, action
):
    data = result(f"эй аки {action} дисконт")
    original = deepcopy(data)
    match = Mock(side_effect=votes)
    monkeypatch.setattr(ds, "_match", match)
    expected = action + " дискорд" if all(votes) else ""
    assert ds.discord_command(None, data, PCM) == expected
    assert data == original
    assert match.call_args_list[0].args == (None, PCM[11200:], action + " ")
    if votes[0]:
        offset = 6400 * (len(action.split()) + 2)
        assert match.call_args_list[1].args == (None, PCM[offset : offset + 6400], "")
