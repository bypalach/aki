"""Isolated archive tests with a tiny, fixed synthetic model. No real download."""

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from aki.asr_manifest import FILES, GIGA_PACKAGE
from aki.giga_pack import install_archive
from aki.models import CAT, GIGA, Model, install, valid


@pytest.fixture
def pack(tmp_path, monkeypatch):
    payloads = {
        "encoder.int8.onnx": b"A" * 4096,
        "tokens.txt": b"B" * 16,
        "LICENSE": b"MIT",
    }
    root = tmp_path / "Тест моделей"
    filename = tmp_path / "Архив.tar.bz2"
    key = CAT[GIGA].file
    monkeypatch.setitem(
        FILES,
        key,
        {
            n: (len(data), hashlib.sha256(data).hexdigest())
            for n, data in payloads.items()
        },
    )

    def make(bad=""):
        with tarfile.open(filename, "w:bz2") as archive:
            for name, data in [
                ("../escape.txt", b"never"),
                ("export.py", b"never"),
                *list(payloads.items()),
            ]:
                if bad == "omit" and name == "tokens.txt":
                    continue
                if bad == "digest" and name == "tokens.txt":
                    data = b"X" * len(data)
                info = tarfile.TarInfo(GIGA_PACKAGE + "/" + name)
                info.size = len(data)
                if bad == "link" and name == "tokens.txt":
                    info.type = tarfile.SYMTYPE
                    info.linkname = "../escape.txt"
                archive.addfile(info, io.BytesIO(data))
                if bad == "duplicate" and name == "tokens.txt":
                    archive.addfile(info, io.BytesIO(data))
        monkeypatch.setitem(
            CAT,
            GIGA,
            Model(
                key,
                filename.stat().st_size,
                hashlib.sha256(filename.read_bytes()).hexdigest(),
                "https://example.invalid/giga.tar.bz2",
                "MIT",
            ),
        )
        return filename

    return root, root / key, make


def test_local_offline_import_only_installs_checked_members(pack, monkeypatch):
    root, dest, make = pack
    source = make()
    monkeypatch.setattr(
        "aki.giga_pack.download", lambda *args: pytest.fail("network access")
    )
    calls = []
    stages = []

    def progress(n, size):
        calls.append(n / size)

    progress.notice = stages.append
    assert install_archive(root, source, progress) == dest
    assert stages == [
        "Проверка SHA-256 архива",
        "Распаковка GigaAM v4",
        "Проверка распакованных файлов",
    ]
    assert calls == sorted(calls) and calls[-1] == 1
    assert valid(root, GIGA, full=True)
    assert {x.name for x in dest.iterdir()} == set(FILES[dest.name])
    assert (
        not (root / "escape.txt").exists() and not (root.parent / "escape.txt").exists()
    )
    assert source.is_file()
    assert install(root, GIGA) == dest
    (dest / "extra").write_bytes(b"unspecified")
    assert not valid(root, GIGA, full=True)


@pytest.mark.parametrize(
    "bad", ["link", "digest", "omit", "duplicate", "corrupt", "short"]
)
def test_corrupt_archive_preserves_current_installation(pack, bad):
    root, dest, make = pack
    source = make(bad)
    if bad == "corrupt":
        data = source.read_bytes()
        source.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    if bad == "short":
        source.write_bytes(b"bad")
    dest.mkdir(parents=True)
    (dest / "previous").write_text("keep")
    with pytest.raises(ValueError):
        install_archive(root, source)
    assert (dest / "previous").read_text() == "keep"
    assert sorted(root.iterdir()) == [dest]


def test_abort_and_retry_download_without_starting_again(pack, monkeypatch):
    root, dest, make = pack
    source = make()
    calls = []

    def get(url, path, size, sha, progress):
        calls.append(url)
        path.write_bytes(source.read_bytes())
        progress(size, size)

    def abort(n, size):
        if n / size > 0.8:
            raise InterruptedError()

    monkeypatch.setattr("aki.giga_pack.download", get)
    with pytest.raises(InterruptedError):
        install(root, GIGA, abort)
    assert not dest.exists()
    assert (root / (dest.name + ".tar.bz2")).exists()
    install(root, GIGA)
    assert valid(root, GIGA, full=True) and len(calls) == 1
    assert list(root.iterdir()) == [dest]


def test_rollback_on_publish_failure(pack, monkeypatch):
    root, dest, make = pack
    source = make()
    dest.mkdir(parents=True)
    (dest / "previous").write_text("keep")
    original = Path.replace

    def replace(self, target):
        if target == dest:
            raise PermissionError("busy")
        return original(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(PermissionError):
        install_archive(root, source)
    assert (dest / "previous").read_text() == "keep"
    assert list(root.iterdir()) == [dest]
