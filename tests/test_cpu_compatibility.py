"""The build host may support newer instructions than the target Windows PC."""

import hashlib
import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from aki import hardware, vision
from aki import llm_runtime as rt
from installer.check_cpu import verify_features


@pytest.mark.parametrize("phase", ["import", "load", "generate"])
@pytest.mark.parametrize(
    "message", ["exception: illegal instruction", "Windows exception 0xC000001D"]
)
def test_native_instruction_failure_is_not_a_corrupt_gguf(phase, message):
    err = rt.failure(OSError(message + " C:/private.gguf"), phase)
    assert err.code == "AI_CPU"
    assert "AVX2" in str(err) and "private" not in str(err)


def test_reject_cpu_specific_windows_wheels():
    verify_features("CPU : AVX = 1 | AVX2 = 1 | FMA = 1 | AVX512 = 0 |")
    for features in (
        "",
        "AVX = 1",
        "AVX2 = 0",
        "AVX2 = 1 | AVX512 = 1",
        "AVX2 = 1 | AVX_VNNI = 1",
        "AVX2 = 1 | AMX_INT8 = 1",
    ):
        with pytest.raises(RuntimeError):
            verify_features(features)


def test_win11_worker_refuses_missing_avx2_before_native_import(tmp_path, monkeypatch):
    check = Mock(return_value=0)
    fake = SimpleNamespace(platform="win32", frozen=True)
    monkeypatch.setattr(rt, "sys", fake)
    monkeypatch.setattr(
        rt,
        "ctypes",
        SimpleNamespace(
            windll=SimpleNamespace(
                kernel32=SimpleNamespace(IsProcessorFeaturePresent=check)
            )
        ),
    )
    monkeypatch.setattr(rt, "ensure_output", lambda: False)
    monkeypatch.setitem(sys.modules, "llama_cpp", None)
    blob = struct.pack("<4sIQQ", b"GGUF", 3, 1, 1)
    path = tmp_path / "test.gguf"
    path.write_bytes(blob)
    pipe = Mock()
    rt._worker(pipe, path, hashlib.sha256(blob).hexdigest(), {})
    check.assert_called_once_with(40)
    event, error = pipe.send.call_args.args[0]
    assert event == "error" and error[0] == "AI_CPU"
    with pytest.raises(rt.ModelError, match="AVX2"):
        vision.describe(None, "")
    check.return_value = 1
    rt.check_cpu()


def test_inventory_does_not_call_native_backend_on_packaged_windows(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(hardware, "sys", SimpleNamespace(platform="win32", frozen=True))
    monkeypatch.setattr(hardware, "query", lambda _: None)
    monkeypatch.setattr(hardware, "nvidia", lambda: "")
    monkeypatch.setattr(hardware, "devices", list)
    backend = Mock()
    monkeypatch.setitem(sys.modules, "llama_cpp", backend)
    info, _ = hardware.discover(tmp_path)
    assert info["Выгрузка слоёв на GPU"] == "Недоступна в этой сборке"
    backend.llama_supports_gpu_offload.assert_not_called()
