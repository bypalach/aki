"""Recheck a disputed name without substituting similar words by text."""

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from aki.voice import Recognizer

PCM = bytes(6400) + b"\x01\x02" * 6400 + b"\x03\x04" * 11000


def sample(word="окей"):
    return {
        "text": word + " усни",
        "result": [
            {"word": word, "start": 0.2, "end": 0.6, "conf": 1.0},
            {"word": "усни", "start": 0.6, "end": 1.0, "conf": 0.79},
        ],
        "spk_frames": 71,
    }


def candidate(word="аки", conf=0.95):
    return {"text": word, "result": [{"word": word, "conf": conf, "start": 0.1}]}


def decoders(monkeypatch, *responses):
    def decoder(response):
        fake = Mock()
        fake.FinalResult.return_value = json.dumps(response)
        return fake

    items = [decoder(x) for x in responses]
    factory = Mock(side_effect=items)
    monkeypatch.setitem(sys.modules, "vosk", SimpleNamespace(KaldiRecognizer=factory))
    return factory, items


def test_next_syllable_excluded_and_both_decoders_required(monkeypatch, tmp_path):
    rec = Recognizer(tmp_path)
    data = sample()
    factory, items = decoders(monkeypatch, candidate(), candidate(conf=0.91))
    rec.resolve_name(data, PCM)
    assert data["text"] == "аки усни"
    assert data["result"][0] == dict(sample()["result"][0], word="аки", conf=0.91)
    assert data["result"][1] == sample()["result"][1]
    assert data["spk_frames"] == 71
    for call, item in zip(factory.call_args_list, items, strict=True):
        assert {"аки", "окей", "[unk]"} <= set(json.loads(call.args[2]))
        audio = item.AcceptWaveform.call_args.args[0]
        assert b"\x03\x04" not in audio and PCM[6400:19200] in audio


@pytest.mark.parametrize(
    "bad",
    [
        candidate("окей"),
        candidate(conf=0.89),
        {},
        candidate("[unk]"),
        candidate("аки окей"),
    ],
)
def test_no_rewrite_if_either_decoder_disagrees(monkeypatch, tmp_path, bad):
    rec = Recognizer(tmp_path)
    for answers in [(bad,), (candidate(), bad)]:
        data = sample()
        decoders(monkeypatch, *answers, candidate("окей", 1))
        rec.resolve_name(data, PCM)
        assert data == sample()


@pytest.mark.parametrize("word", ["таки", "паки", "маки", "пока", "аки"])
def test_similar_words_and_clear_names_skip_repair(monkeypatch, tmp_path, word):
    factory, _ = decoders(monkeypatch)
    data = sample(word)
    Recognizer(tmp_path).resolve_name(data, PCM)
    factory.assert_not_called()
    assert data == sample(word)


def test_no_word_timing_means_no_extra_vote(monkeypatch, tmp_path):
    factory, _ = decoders(monkeypatch)
    rec = Recognizer(tmp_path)
    for target in (
        {},
        {"start": -1, "end": 0.1},
        {"start": 0.5, "end": 0.1},
        {"start": 0, "end": 10},
    ):
        assert rec.aligned_name(PCM, target) == 0
    factory.assert_not_called()


@pytest.mark.parametrize("start", [0.0, 0.03, 0.06])
def test_missing_leading_silence_is_restored_only_for_the_wake(
    monkeypatch, tmp_path, start
):
    rec = Recognizer(tmp_path)
    data = sample()
    data["result"][0].update(start=start)
    source = bytes((17, 34)) * 9600 + bytes((119, 51)) * 8400
    _, items = decoders(
        monkeypatch, candidate("окей"), candidate(), candidate(conf=0.94)
    )
    rec.resolve_name(data, source)
    margin = round(16000 * (0.09 - start))
    assert data["text"] == "аки усни"
    assert data["result"][0]["conf"] == 0.94
    assert data["result"][0]["start"] == start
    assert data["result"][1] == sample()["result"][1]
    assert data["spk_frames"] == 71
    for extra, item in zip((3200, 0), items[1:], strict=True):
        audio = item.AcceptWaveform.call_args.args[0]
        assert audio == bytes(extra + 2 * margin) + source[:19200] + bytes(3600)


@pytest.mark.parametrize("reply", [candidate("окей"), candidate(conf=0.89), {}])
def test_padding_cannot_activate_on_disagreement(monkeypatch, tmp_path, reply):
    data = sample()
    data["result"][0].update(start=0)
    decoders(monkeypatch, candidate("окей"), candidate(), reply, candidate("окей", 1.0))
    Recognizer(tmp_path).resolve_name(data, PCM)
    assert data["text"] == "окей усни"
    assert data["result"][0]["word"] == "окей"


@pytest.mark.parametrize("timestamp", [None, -1, float("nan"), "0.1", 1.2])
def test_invalid_timing_does_not_trigger_a_repair(monkeypatch, tmp_path, timestamp):
    data = sample()
    data["result"][0]["start"] = timestamp
    factory, _ = decoders(monkeypatch)
    Recognizer(tmp_path).resolve_name(data, PCM)
    factory.assert_not_called()
    assert data["text"] == "окей усни"
