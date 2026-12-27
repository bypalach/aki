"""The wake replay must observe authorization without executing any actions."""

from contextlib import closing
from unittest.mock import Mock

import numpy as np
import pytest

from aki.speech.capture import FRAME
from aki.speech.endpoint import Segment
from aki.storage import Store
from checks import wake_gate020 as gate


@pytest.fixture
def router(tmp_path):
    with closing(Store(tmp_path)) as db:
        yield gate.Gate(tmp_path, db)


def sample(hit=True, *, isolated=False):
    return Segment(np.zeros(FRAME, "f"), 0, FRAME, 0, hit, only_wake=isolated)


def utterance(text):
    return {"backend": "giga", "text": text, "signal_ok": True}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Баки", "discard"),
        ("Активация", "discard"),
        ("Таки", "discard"),
        ("Окей", "wait"),
        ("Аки", "wait"),
        ("", "wait_confirm"),
        ("Который час", "proposal"),
        ("Аки, который час", "submit"),
    ],
)
def test_observe_outcomes_without_dispatch(router, text, expected):
    router.decode = Mock(return_value=utterance(text))
    assert router.process("giga", sample()) == expected
    assert router.offer_command.call_count == (expected == "proposal")
    assert router.submit.call_count == (expected == "submit")


def test_alias_veto_when_disabled(router):
    router.db.set("okay", False)
    router.decode = Mock(return_value=utterance("Окей"))
    assert router.process("giga", sample(isolated=True)) == "discard"


def test_followup_carries_provisional_status_and_counts_expiry(router):
    router.decode = Mock(
        side_effect=map(utterance, ["", "Который час", "Аки", "Который час", "Аки"])
    )
    seg = sample(isolated=True)
    req = sample(False)
    rows = [
        gate.Trial(1, "Баки", seg, req),
        gate.Trial(2, "Таки", seg, req),
        gate.Trial(3, "Баки", seg, None),
    ]
    result = router.replay("giga", rows)
    assert result["initial"] == {"wait": 2, "wait_confirm": 1}
    assert result["followup"] == {"timeout": 1, "proposal": 1, "submit": 1}


def test_selected_windows_keep_rng_history_and_following_audio(monkeypatch):
    def scenario(data, n, rng):
        return "speech", str(n), rng.normal(size=gate.PREFIX + FRAME)

    monkeypatch.setattr(gate, "scenario", scenario)
    all_rows = list(gate.windows({}, None, 6))
    selected = list(gate.windows({}, ["2", "5"], 6))
    index, label, previous, x, future = selected[0]
    assert index == 2 and label == "2"
    assert np.array_equal(previous, all_rows[1][3][-gate.PREFIX :])
    assert np.array_equal(x, all_rows[2][3])
    assert np.array_equal(future, [all_rows[3][3], all_rows[4][3]])
    assert selected[-1][-1] == []


def test_collect_keeps_only_first_followup_within_budget(monkeypatch):
    from types import SimpleNamespace

    runner = SimpleNamespace(data={}, endpoint=Mock(), candidates=0)
    runner.endpoint.ring.offset = gate.PREFIX + gate.SIZE
    final = (gate.TAIL - gate.SIZE) // FRAME * FRAME
    prev = np.zeros(gate.PREFIX, "f")
    scene = np.zeros(gate.SIZE, "f")
    extra = np.ones(gate.SIZE, "f")

    def windows(*args):
        yield 0, "Баки", prev, scene, [extra, extra]

    captured = []

    def feed(endpoint, samples):
        captured.append(len(samples))
        if samples is scene:
            runner.candidates += 1
            yield gate.PREFIX + gate.SIZE, sample()
        elif len(samples) == final:
            yield gate.PREFIX + 2 * gate.SIZE + final, sample(False)
            raise AssertionError("Read beyond first possible follow-up")

    monkeypatch.setattr(gate, "windows", windows)
    monkeypatch.setattr(gate, "feed", feed)
    trials, summary, labels = gate.collect(runner, None, 3)
    assert labels == {"Баки": 1} and summary["tagged"] == 1
    assert captured == [gate.PREFIX, gate.SIZE, gate.SIZE, final]
    assert trials[0].segment.hit and not trials[0].following.hit


def test_separated_wake_with_extra_consonant_only_offers_after_acoustic_match(router):
    # Whisper Small on the same aidar segment as GigaAM's «аке который час».
    def decode(*_):
        return {"backend": "small", "text": "акли, который час", "signal_ok": True}

    router.decode = decode
    assert router.process("small", sample(False)) == "discard"
    assert router.process("small", sample()) == "proposal"
    assert router.offer_command.call_args.args[0].command == "который час"
    assert router.offer_command.call_args.kwargs["acoustic"]
    router.submit.assert_not_called()
    router.db.set("verify", True)
    assert router.process("small", sample()) == "discard"
    router.offer_command.assert_not_called()


@pytest.mark.parametrize(
    "text",
    [
        "акли, не открывай дискорд",
        "акли, открой дискорд и закрой окно",
        "акли, выключи компьютер",
        "акли который час",
        "акции, который час",
        "таки, который час",
        "окей, который час",
        "активация, который час",
        "акли, найди какой сегодня день",
    ],
)
def test_acoustic_recovery_never_drops_negations_or_adds_a_wake(router, text):
    router.db.set("okay", False)
    router.decode = Mock(return_value=utterance(text))
    assert router.process("small", sample()) in ("discard", "clarify")
    router.submit.assert_not_called()
    router.offer_command.assert_not_called()


@pytest.mark.parametrize("text", ["OK", "Ок", "Okay", "Baki", "Эй, Baki"])
def test_alternate_spellings_of_competing_stt_output_do_not_invite(router, text):
    router.db.set("okay", False)
    router.decode = Mock(return_value=utterance(text))
    assert router.process("giga", sample(isolated=True)) == "discard"
