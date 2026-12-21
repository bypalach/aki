"""Refuse to ship an x64 build tied to the build server's CPU."""

import ctypes
import re


def verify_features(features):
    # ggml_cpu_has_* reports compile-time defines for the pinned ggml backend.
    enabled = set(re.findall(r"\b([A-Z0-9_]+)\s*=\s*1\b", features))
    if "AVX2" not in enabled or any(
        key.startswith(("AVX512", "AMX", "AVX_VNNI")) for key in enabled
    ):
        raise RuntimeError(
            "Expected a portable AVX2 ggml build. Create a fresh build environment "
            "and install the pinned source with --no-cache-dir."
        )


def main():
    supports = ctypes.windll.kernel32.IsProcessorFeaturePresent
    print("Windows host CPU flags: AVX2", supports(40), "AVX512F", supports(41))
    if not supports(40):
        raise RuntimeError("The Windows build host needs AVX2 for the CPU check.")
    import llama_cpp

    llama_cpp.llama_backend_init()
    try:
        features = llama_cpp.llama_print_system_info().decode("ascii", "replace")
        print("llama.cpp compiled CPU flags:", features, flush=True)
        verify_features(features)
    finally:
        llama_cpp.llama_backend_free()


if __name__ == "__main__":
    main()
