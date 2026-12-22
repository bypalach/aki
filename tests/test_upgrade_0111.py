"""Use synthetic release downloads. No installer or script runs in these tests."""

import hashlib

import pytest
import requests

from aki.transfers import TransferError
from checks import windows_installer as installer


def test_baseline_rejects_nonhosted_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "self-hosted")
    monkeypatch.setattr(installer, "fetch", lambda *_: pytest.fail("download"))
    with pytest.raises(SystemExit, match="disposable runner"):
        installer.published_baseline(tmp_path, "0.1.11")


@pytest.mark.parametrize("version", ["0.1.11", "0.1.12"])
@pytest.mark.parametrize("corrupt", [None, "AKI-Setup.exe", "AKI-Check.ps1"])
def test_only_pinned_baseline_and_manifest(tmp_path, monkeypatch, corrupt, version):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    digest = hashlib.sha256(b"sample").hexdigest()
    manifest = (
        f"throw 'no execution'\r\n{digest}  AKI.exe\r\n{digest}  offline/v4_ru.pt\r\n"
    )
    assets = {
        "AKI-Setup.exe": b"test setup",
        "AKI-Check.ps1": manifest.encode("utf-8-sig"),
    }
    pins = {
        name: (len(data), hashlib.sha256(data).hexdigest())
        for name, data in assets.items()
    }
    monkeypatch.setitem(installer.BASELINES, version, pins)

    def get(url, **kwargs):
        name = url.removeprefix(
            f"https://github.com/bypalach/aki/releases/download/v{version}/"
        )
        response = requests.Response()
        response.url = url
        response.status_code = 200
        response._content = (
            assets[name] if corrupt != name else b"x" * len(assets[name])
        )
        response._content_consumed = True
        return response

    monkeypatch.setattr(requests, "get", get)
    if corrupt:
        with pytest.raises(TransferError, match="SHA-256"):
            installer.published_baseline(tmp_path, version)
        assert not (tmp_path / corrupt).exists()
    else:
        setup, expected = installer.published_baseline(tmp_path, version)
        assert setup.read_bytes() == assets["AKI-Setup.exe"]
        assert expected == {
            "AKI.exe": bytes.fromhex(digest),
            "offline/v4_ru.pt": bytes.fromhex(digest),
        }
