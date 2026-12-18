"""Constrain llama.cpp repacking for the shared-memory benchmark only."""

from pathlib import Path
import sys
import llama_cpp.llama as py
from dialog import check

default = py.llama_cpp.llama_model_default_params


def params():
    p = default()
    p.use_extra_bufts = False
    return p


py.llama_cpp.llama_model_default_params = params
print("QA CPU: optional weight repacking disabled for this comparison", flush=True)
check(Path(sys.argv[1]), sys.argv[2], "--custom" in sys.argv)
