"""The independent file verifier must be bound to the exact files of a build."""

from pathlib import Path
import hashlib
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
