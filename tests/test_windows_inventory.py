"""Read-only adapter probes on a real Windows kernel. No simulated input or launches."""

import os
from pathlib import Path

import pytest

from aki import places, windows

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows API read-only probes")


def test_windows_known_profile():
    profile = places.known_folder("5E6C858F-0E22-4760-9AFE-EA3317B67173")
    assert profile.is_absolute() and profile.is_dir()


def test_windows_registered_paths_have_supported_types():
    index = windows.scan()
    for value in index.values():
        if value.startswith(windows.APP_DIR):
            assert windows.APP_ID.fullmatch(value[len(windows.APP_DIR) :])
        else:
            assert Path(value).suffix.lower() in (".lnk", ".exe")


def test_windows_installed_adapter_methods():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSession as Session,
    )
    from pycaw.utils import AudioUtilities

    for name in (
        "try_skip_next_async",
        "try_skip_previous_async",
        "try_stop_async",
        "try_change_playback_rate_async",
        "try_change_playback_position_async",
        "try_change_shuffle_active_async",
        "get_timeline_properties",
    ):
        assert callable(getattr(Session, name))
    for name in ("SetDefaultDevice", "GetSpeakers", "GetMicrophone", "GetAllDevices"):
        assert callable(getattr(AudioUtilities, name))
