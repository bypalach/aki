"""Exercise launch failures, file replacement, and the diagnostic allowlist."""

import hashlib
import os
import struct
from contextlib import closing
from dataclasses import replace
from unittest.mock import Mock

import pytest

from aki import diagnostics
from aki import llm_runtime as rt
from aki.assistant import create
from aki.models import CAT
from aki.storage import Store

KEY = "Qwen3 1.7B"


def test_replacing_gguf_with_same_size_and_date_revalidates(tmp_path, monkeypatch):
    with closing(Store(tmp_path)) as db:
        db.set("llm", KEY)
        e = create(db, desktop=Mock())
        e.ai.models_root.mkdir()
        path = e.ai.models_root / CAT[KEY].file
        path.write_bytes(b"first")
        monkeypatch.setitem(CAT, KEY, replace(CAT[KEY], size=5))
        load = Mock(side_effect=[Mock(), Mock()])
        monkeypatch.setattr("aki.intelligence.LocalModel", load)
        old = e.ai.load()
        assert old is e.ai.load()
        replacement = tmp_path / "update.gguf"
        replacement.write_bytes(b"other")
        info = path.stat()
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, path)
        assert path.stat().st_mtime_ns == info.st_mtime_ns
        assert e.ai.load() is not old
        old.close.assert_called_once()
        assert load.call_count == 2
        e.ai.unload()


@pytest.mark.parametrize(
    "header",
    [
        b"GGUF\x03",
        struct.pack("<4sIQQ", b"GGUF", 3, 0, 1),
        struct.pack("<4sIQQ", b"GGUF", 3, 1, 0),
    ],
)
def test_header_refused_before_native_load(tmp_path, monkeypatch, header):
    monkeypatch.setattr(rt, "ensure_output", lambda: False)
    native = Mock()
    monkeypatch.setattr(rt, "load_native", native)
    path = tmp_path / "private.gguf"
    path.write_bytes(header)
    pipe = Mock()
    rt._worker(pipe, path, hashlib.sha256(header).hexdigest(), {})
    kind, (code, message) = pipe.send.call_args.args[0]
    assert kind == "error" and code == "AI_FORMAT"
    assert "private" not in message
    native.assert_not_called()


@pytest.mark.parametrize("stage", ["Pipe", "Process", "start"])
def test_spawn_failure_is_classified_and_pipes_closed(tmp_path, monkeypatch, stage):
    ctx = Mock()
    endpoints = (Mock(), Mock())
    ctx.Pipe.return_value = endpoints
    if stage == "start":
        fn = ctx.Process.return_value.start
    else:
        fn = getattr(ctx, stage)
    fn.side_effect = PermissionError("private path")
    monkeypatch.setattr(rt.multiprocessing, "get_context", lambda _: ctx)
    with pytest.raises(rt.ModelError) as exc:
        rt.LocalModel(tmp_path / "unused", "", Mock())
    assert exc.value.code == "AI_SPAWN" and "private" not in str(exc.value)
    if stage != "Pipe":
        for pipe in endpoints:
            pipe.close.assert_called_once()


@pytest.mark.parametrize(
    "exit_code,code",
    [
        (0xC000001D, "AI_CPU"),
        (0xC0000017, "AI_RAM"),
        (0xC0000135, "AI_IMPORT"),
        (0xC0000139, "AI_IMPORT"),
        (0xC000007B, "AI_IMPORT"),
        (-1073741819, "AI_EXIT"),
    ],
)
def test_native_exit_codes_remain_exportable(exit_code, code):
    model = object.__new__(rt.LocalModel)
    model.process = Mock(exitcode=exit_code)
    error = model.crash()
    assert error.code == code and code in diagnostics.STEPS
    assert str(error) == rt.INSTRUCTIONS[code]
