"""Recovery and performance decisions exercised without a device or a real game."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from aki.speech import performance
from aki.speech.backends import Pool
from aki.voice import Voice


@pytest.mark.parametrize("previous", [-2, 0, 1])
def test_thread_priority_restored_on_error(monkeypatch, previous):
    process = Mock()
    process.GetThreadPriority.return_value = previous
    monkeypatch.setattr(performance, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(
        sys.modules, "win32api", SimpleNamespace(GetCurrentThread=lambda: 42)
    )
    monkeypatch.setitem(sys.modules, "pywintypes", SimpleNamespace(error=OSError))
    monkeypatch.setitem(sys.modules, "win32process", process)
    with pytest.raises(ValueError), performance.decoding_priority(True):
        raise ValueError("synthetic inference failure")
    calls = [] if previous < -1 else [call(42, -1), call(42, previous)]
    assert process.SetThreadPriority.call_args_list == calls


def test_game_releases_whisper_loads_cpu_then_restores(monkeypatch, tmp_path):
    from aki.speech import whisper_pack

    opts = {"stt_device": "auto", "stt_threads": 4, "stt_beam": 3}
    pool = Pool(tmp_path, None, opts)
    monkeypatch.setattr(whisper_pack, "valid", lambda *args, **kwargs: True)
    ct = SimpleNamespace(
        get_cuda_device_count=lambda: 1,
        get_supported_compute_types=lambda _: {"int8", "float16"},
    )
    model = Mock()
    model.return_value.transcribe.return_value = ([], None)
    monkeypatch.setitem(sys.modules, "ctranslate2", ct)
    monkeypatch.setitem(
        sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=model)
    )
    pool.warmup("small")
    assert model.call_args.kwargs["device"] == "cuda"
    pool.release_whisper()
    assert pool.active is None and not pool.backends["small"].loaded
    pool.limited = True
    pool.warmup("small")
    assert model.call_args.kwargs["device"] == "cpu"
    assert model.call_args.kwargs["cpu_threads"] == 1
    assert model.return_value.transcribe.call_args.kwargs["beam_size"] == 1
    pool.limited = False
    pool.warmup("small")
    assert model.call_args.kwargs["device"] == "cuda"
    assert model.call_args.kwargs["cpu_threads"] == 4
    assert model.return_value.transcribe.call_args.kwargs["beam_size"] == 3
    assert model.call_count == 3


def test_reconnect_after_long_unplug(monkeypatch):
    v = Mock(db={}, notify=Mock())
    v.cancel.is_set.return_value = False
    v.cancel.wait.side_effect = [False] * 6 + [True]
    v.listen.side_effect = [True, False]
    devices = Mock(side_effect=[[], None, [], [], [(7, "USB", 1, 0)]])
    monkeypatch.setattr("aki.voice.denied", lambda: False)
    monkeypatch.setattr("aki.voice.devices", devices)
    Voice.run_capture(v, "continuous")
    assert devices.call_count == 5
    assert v.listen.call_args_list == [call("continuous", buffered=True)] * 2
    assert max(c.args[0] for c in v.cancel.wait.call_args_list) == 4
    v.notify.assert_called_once_with("mic", "off")


@pytest.mark.parametrize("hard_mute,denied", [(True, False), (False, True)])
def test_reconnect_never_reopens_after_privacy_change(monkeypatch, hard_mute, denied):
    v = Mock(db={"hard_mute": hard_mute})
    v.cancel.is_set.return_value = False
    v.cancel.wait.side_effect = [False, False, True]
    v.listen.return_value = True
    monkeypatch.setattr("aki.voice.denied", lambda: denied)
    devices = Mock()
    monkeypatch.setattr("aki.voice.devices", devices)
    Voice.run_capture(v, "continuous")
    devices.assert_not_called()
    v.listen.assert_called_once_with("continuous", buffered=True)
