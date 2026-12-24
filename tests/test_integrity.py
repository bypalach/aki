"""Download interruption, hash verification, release filtering and recovery."""

import hashlib
from unittest.mock import Mock
import pytest
from aki.models import download, CAT
from aki.updates import releases, version
from aki.storage import Store
from aki.assistant import create
from aki.hardware import recommend, MODES
from aki.russian import spoken
from aki.hotkeys import parse

DATA = b"local model data"
SHA = hashlib.sha256(DATA).hexdigest()


class Response:
    def __init__(self, part, offset=None):
        self.part = part
        self.status_code = 206 if offset is not None else 200
        self.headers = {"Content-Range": f"bytes {offset}-15/16"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield self.part


@pytest.mark.parametrize("supports_range", [True, False])
def test_resume(tmp_path, monkeypatch, supports_range):
    f = tmp_path / "model.bin"
    get = Mock(
        side_effect=[
            Response(DATA[:4]),
            Response(DATA[4:], 4) if supports_range else Response(DATA),
        ]
    )
    monkeypatch.setattr("aki.models.requests.get", get)
    with pytest.raises(ValueError):
        download("https://example.invalid", f, len(DATA), SHA)
    assert not f.exists()
    download("https://example.invalid", f, len(DATA), SHA)
    assert get.call_args.kwargs["headers"]["Range"] == "bytes=4-"
    assert f.read_bytes() == DATA


def test_corrupt(tmp_path, monkeypatch):
    f = tmp_path / "weights"
    f.write_bytes(b"old")
    monkeypatch.setattr("aki.models.requests.get", Mock(return_value=Response(DATA)))
    with pytest.raises(ValueError):
        download("https://example.invalid", f, len(DATA), "0" * 64)
    assert f.read_bytes() == b"old" and not f.with_suffix(".part").exists()


def test_releases(monkeypatch):
    def release(tag, sha=SHA, url=None):
        return dict(
            draft=False,
            prerelease=False,
            tag_name=tag,
            assets=[
                dict(
                    browser_download_url=url
                    or f"https://github.com/test/project/releases/download/{tag}/AKI-Setup.exe",
                    digest="sha256:" + sha,
                    size=16,
                )
            ],
        )

    api = Mock()
    api.json.return_value = [
        release("v0.0.1"),
        release("0.2.0"),
        release("0.2.1"),
        release("0.3.1", ""),
        release("0.4.0", url="http://example.org"),
        release("1.1.0-rc"),
    ]
    monkeypatch.setattr("aki.updates.requests.get", Mock(return_value=api))
    found = releases("test/project")
    assert [(r.version, r.newer) for r in found] == [
        ("0.2.1", True),
        ("0.2.0", False),
        ("v0.0.1", False),
    ]
    with pytest.raises(ValueError):
        releases("../x")
    with pytest.raises(ValueError):
        version("v10.2.x")


def test_restart(tmp_path):
    db = Store(tmp_path)
    engine = create(db)
    engine.run("напомни через 1 час встреча")
    engine.run("запомни что мне нравится музыка")
    db.set("quiet", True)
    db.close()
    fresh = Store(tmp_path)
    assert fresh.get("quiet") is True
    assert fresh.rows("memory")[0][1] == "мне нравится музыка"
    assert fresh.rows("alarm")[0][1] == "встреча"
    assert all("музыка" not in r[1] for r in fresh.rows("event"))
    fresh.close()


def test_catalog():
    assert all(
        len(m.sha) == 64 and m.size > 0 and m.url.startswith("https://")
        for m in CAT.values()
    )
    assert len({m.file for m in CAT.values()}) == len(CAT)


def test_modes():
    assert [recommend(n, 40) for n in [8, 16, 32]] == MODES[:3]
    assert MODES[3:] == ["Игровой"]
    assert recommend(64, 2) == MODES[0]


def test_silero_numbers():
    assert spoken("12:40") == "двенадцать часов сорок минут"
    assert spoken("21%") == "двадцать один процент"
    assert spoken("15%") == "пятнадцать процентов"
    assert spoken("4") == "четыре"


def test_hotkey():
    assert parse("Ctrl+Space") == (0x4002, 32)
    with pytest.raises(ValueError):
        parse("Space")


def test_asr_archive_is_checked_and_repaired(tmp_path, monkeypatch):
    from aki import models
    import io, zipfile

    model_name = "proof"
    folder = "example-1.0"
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as archive:
        archive.writestr(folder + "/am/file.bin", DATA)
        archive.writestr("../never-created", b"unlisted")
    raw = z.getvalue()
    monkeypatch.setitem(
        models.CAT,
        model_name,
        models.Model(
            folder,
            len(raw),
            hashlib.sha256(raw).hexdigest(),
            "https://example.invalid/data.zip",
        ),
    )
    monkeypatch.setitem(models.FILES, folder, {"am/file.bin": (len(DATA), SHA)})
    fetch = Mock(side_effect=lambda *a, **kw: Response(raw))
    monkeypatch.setattr("aki.models.requests.get", fetch)
    p = models.install(tmp_path, model_name)
    assert models.valid(tmp_path, model_name, full=True)
    assert not (tmp_path / "never-created").exists()
    assert models.install(tmp_path, model_name) == p and fetch.call_count == 1
    (p / "am/file.bin").write_bytes(b"x" * len(DATA))
    assert not models.valid(tmp_path, model_name, full=True)
    models.install(tmp_path, model_name)
    assert models.valid(tmp_path, model_name, full=True) and fetch.call_count == 2
    assert len(list(tmp_path.glob("*.damaged-*"))) == 1
    (p / "other.bin").write_bytes(b"untrusted")
    assert not models.valid(tmp_path, model_name, full=True)


def test_pause_keeps_partial(tmp_path, monkeypatch):
    f = tmp_path / "model.bin"

    def stop(n, size):
        raise InterruptedError()

    monkeypatch.setattr(
        "aki.models.requests.get", Mock(return_value=Response(DATA[:3]))
    )
    with pytest.raises(InterruptedError):
        download("https://example.invalid", f, len(DATA), SHA, stop)
    assert f.with_suffix(".bin.part").read_bytes() == DATA[:3] and not f.exists()
