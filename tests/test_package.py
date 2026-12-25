"""The independent file verifier must be bound to the exact files of a build."""

import hashlib
from pathlib import Path

import pytest

from installer.package import verifier


def test_verifier_bound_to_build(tmp_path):
    from aki import __version__

    app = tmp_path / "AKI.exe"
    app.write_bytes(b"test bytes")
    document = tmp_path / "план.txt"
    document.write_text("Тест", encoding="utf-8")
    result = tmp_path / "AKI-Check.ps1"
    verifier(result, [(app, app.name), (document, "docs/план.txt")])
    assert result.read_bytes().startswith(b"\xef\xbb\xbf")
    script = result.read_text(encoding="utf-8-sig")
    assert "@@FILE_HASHES@@" not in script
    assert "@@VERSION@@" not in script
    assert __version__ in script
    for path, name in [(app, app.name), (document, "docs/план.txt")]:
        assert f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}\n" in script
    assert str(Path(tmp_path)) not in script


@pytest.mark.parametrize(
    "name", ["aki.EXE", "/other.dll", "other:stream", "../example", "bad\nname", "'@"]
)
def test_verifier_rejects_unsafe_or_duplicate_entries(tmp_path, name):
    file = tmp_path / "data"
    file.write_bytes(b"input")
    script = tmp_path / "out.ps1"
    with pytest.raises(ValueError):
        verifier(script, [(file, "AKI.exe"), (file, name)])
    assert not script.exists()


@pytest.mark.parametrize(
    "name",
    [
        "models/encoder.int8.onnx",
        "models/decoder.ONNX",
        "v4_ru.pt",
        "model.safetensors",
        "final.mdl",
        "local.gguf",
        "giga.tar.bz2",
        "AKI-voice-ru.zip",
        "owner.dpapi",
        "phone-key.pem",
        "user.key",
        "aki.db",
        "aki.db-wal",
        "recording.wav",
    ],
)
def test_no_weights_or_personal_data_in_archives(tmp_path, name):
    from installer.package import archive

    source = tmp_path / "input"
    source.write_bytes(b"data")
    path = tmp_path / "dist.zip"
    path.write_bytes(b"previous")
    with pytest.raises(ValueError, match="Unexpected archive entry"):
        archive(path, [(source, name)])
    assert path.read_bytes() == b"previous"
    assert not path.with_suffix(".zip.part").exists()


def test_public_certificate_bundle_is_included(tmp_path):
    import zipfile

    from installer.package import archive

    cert = tmp_path / "cacert.pem"
    cert.write_bytes(b"public")
    name = "_internal/certifi/cacert.pem"
    path = tmp_path / "dist.zip"
    archive(path, [(cert, name)])
    with zipfile.ZipFile(path) as bundle:
        assert bundle.read("AKI/" + name) == b"public"


def test_release_version_agrees_across_windows_packaging():
    import tomllib
    from xml.etree import ElementTree

    from aki import __version__
    from installer.package import ROOT

    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"][
        "version"
    ]
    assert version == __version__
    identity = ElementTree.parse(ROOT / "installer/AKI.manifest").find(
        "{*}assemblyIdentity"
    )
    assert identity.get("version") == version + ".0"
    assert identity.get("processorArchitecture") == "amd64"
    setup = (ROOT / "installer/installer.iss").read_text("utf-8").splitlines()
    assert f'#define Version "{version}"' in setup
    assert "AppVersion={#Version}" in setup
    assert "VersionInfoVersion={#Version}.0" in setup


def test_upgrade_fixture_detects_data_loss(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from checks.windows_installer import seed_data, verify_data

    # CI on Windows exercises real DPAPI through checks.windows_installer.
    fake = SimpleNamespace(
        CryptProtectData=lambda data, *_: b"test:" + data,
        CryptUnprotectData=lambda data, *_: (None, data[5:]),
    )
    monkeypatch.setitem(sys.modules, "win32crypt", fake)
    root = tmp_path / "AKI"
    seed_data(root)
    verify_data(root)
    (root / "Documents/Проверка.txt").write_text("изменено", encoding="utf-8")
    with pytest.raises(RuntimeError, match="document"):
        verify_data(root)
    (root / "Documents/Проверка.txt").write_text("Черновик", encoding="utf-8")
    (root / "conversation.dpapi").unlink()
    with pytest.raises(RuntimeError, match="conversation"):
        verify_data(root)


@pytest.mark.parametrize(
    "build, product, cpu, wine, allowed",
    [
        (19045, 1, "AMD64", False, False),
        (22000, 1, "AMD64", False, True),
        (26100, 1, "AMD64", False, True),
        (26100, 3, "AMD64", False, False),
        (26100, 1, "ARM64", False, False),
        (26100, 1, "AMD64", True, False),
    ],
)
def test_windows_client_gate(build, product, cpu, wine, allowed):
    from types import SimpleNamespace

    from checks.windows_client import require_client

    version = SimpleNamespace(major=10, build=build, product_type=product)
    if allowed:
        require_client(version, cpu, wine)
    else:
        with pytest.raises(SystemExit):
            require_client(version, cpu, wine)


def test_windows_client_requires_chromium_result(tmp_path):
    from checks.windows_client import verify_suite

    report = tmp_path / "pytest.xml"
    for name, tag in [("test_phone_browser", "<skipped/>"), ("test_other", "")]:
        report.write_text(
            f'<testsuite><testcase name="{name}">{tag}</testcase></testsuite>',
            encoding="utf-8",
        )
        with pytest.raises(RuntimeError):
            verify_suite(report)
    report.write_text(
        '<testsuite><testcase name="test_phone_browser"/></testsuite>', encoding="utf-8"
    )
    verify_suite(report)


def test_installer_rejects_wrong_windows_file_version(monkeypatch):
    import sys
    from types import SimpleNamespace

    from checks.windows_installer import verify_version

    def info(path, item):
        assert item == "\\"
        return {"FileVersionMS": 1, "FileVersionLS": 4 << 16}

    monkeypatch.setitem(
        sys.modules, "win32api", SimpleNamespace(GetFileVersionInfo=info)
    )
    verify_version(Path("AKI.exe"), "0.1.4")
    with pytest.raises(RuntimeError):
        verify_version(Path("AKI.exe"), "0.1.3")


def test_verifier_traverses_bundled_voice_folder(tmp_path):
    import re
    from installer.bundle_voice import ENTRY

    exe = tmp_path / "AKI.exe"
    exe.write_bytes(b"test")
    script = tmp_path / "check.ps1"
    verifier(script, [(exe, "AKI.exe"), (exe, ENTRY)])
    text = script.read_text("utf-8-sig")
    rule = re.search(r"\$Name -match '([^']+)'\) \{ \$Folders.Push", text)
    assert rule and re.match(rule[1], ENTRY.split("/")[0])


def test_freezer_includes_nested_cli_modules():
    from installer.package import ROOT
    from installer.resources import project_modules

    modules = list(project_modules(ROOT))
    assert len(set(modules)) == len(modules)
    assert {"aki", "aki.speech", "aki.speech.benchmark", "aki.speech.pipeline"} <= set(
        modules
    )
    for name in modules:
        assert not name.endswith(".__init__")
        path = ROOT.joinpath(*name.split("."))
        assert path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()
