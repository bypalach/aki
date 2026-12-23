"""Pinned multilingual CTranslate2 models. Only explicit installation uses the network."""

import shutil
import tempfile
import zipfile
from pathlib import Path

from ..models import _lock, _publish, digest, local_directory
from ..transfers import fetch

# LFS SHA-256 from each model revision. Small files hashed after matching git blob IDs.
REVISIONS = {
    "small": ("Systran", "536b0662742c02347bc0e980a01041f333bce120"),
    "medium": ("Systran", "08e178d48790749d25932bbc082711ddcfdfbc4f"),
    "large-v3-turbo": ("dropbox-dash", "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"),
}
_VOCAB = {
    "tokenizer.json": (
        2203239,
        "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    ),
    "vocabulary.txt": (
        459861,
        "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
    ),
}
FILES = {
    "small": {
        **_VOCAB,
        "config.json": (
            2370,
            "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
        ),
        "model.bin": (
            483546902,
            "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        ),
    },
    "medium": {
        **_VOCAB,
        "config.json": (
            2257,
            "3622a2ddc41ec0e0fd4e68c13c6830f03b90c38d89aaad184de02c8c642cf807",
        ),
        "model.bin": (
            1527906378,
            "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae",
        ),
    },
    "large-v3-turbo": {
        "config.json": (
            2263,
            "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e",
        ),
        "preprocessor_config.json": (
            340,
            "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711",
        ),
        "tokenizer.json": (
            2710337,
            "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd",
        ),
        "vocabulary.json": (
            1068114,
            "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1",
        ),
        "model.bin": (
            1617884929,
            "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da",
        ),
    },
}
SIZES = {key: sum(n for n, sha in files.values()) for key, files in FILES.items()}


def _safe(path):
    return not path.is_symlink() and path.resolve() == path.parent.resolve() / path.name


def _check(folder, key, full):
    if not _safe(folder) or not folder.is_dir():
        return False
    for name, (size, sha) in FILES[key].items():
        path = folder / name
        if not _safe(path) or not path.is_file() or path.stat().st_size != size:
            return False
        if full and digest(path) != sha:
            return False
    # CTranslate2 auto-detects optional files, permit only the pinned data.
    return {p.name for p in folder.iterdir()} == set(FILES[key])


def valid(root, key, *, full=False):
    try:
        return _check(Path(root) / ("faster-whisper-" + key), key, full)
    except (OSError, RuntimeError):
        return False


def _copy_zip(source, stage, key, progress):
    source = Path(source)
    local_directory(source.parent)
    if not _safe(source) or not source.is_file():
        raise ValueError("Укажите локальный ZIP без ссылок.")
    if shutil.disk_usage(stage).free < SIZES[key]:
        raise ValueError("Недостаточно места для распаковки Whisper.")
    done = 0
    with zipfile.ZipFile(source) as archive:
        # No extraction of user-provided filenames, modes, directories or links.
        if sorted(archive.namelist()) != sorted(FILES[key]):
            raise ValueError("Проверьте список файлов в ZIP Whisper.")
        for name, (size, _) in FILES[key].items():
            if archive.getinfo(name).file_size != size:
                raise ValueError("Неверный размер компонента Whisper.")
            with archive.open(name) as src, (stage / name).open("xb") as out:
                while chunk := src.read(256 * 1024):
                    done += len(chunk)
                    out.write(chunk)
                    progress(done, SIZES[key])


def _download(stage, key, progress):
    owner, revision = REVISIONS[key]
    url = f"https://huggingface.co/{owner}/faster-whisper-{key}/resolve/{revision}/"
    if not _safe(stage):
        raise ValueError("Проверьте временную папку Whisper.")
    stage.mkdir(exist_ok=True)
    done = 0
    for name, (size, sha) in FILES[key].items():
        path = stage / name
        if not _safe(path) or (path.exists() and not path.is_file()):
            raise ValueError("Проверьте временные файлы Whisper.")
        if not path.exists() or path.stat().st_size != size or digest(path) != sha:
            fetch(
                (url + name,),
                path,
                size,
                sha,
                lambda n, _, offset=done: progress(offset + n, SIZES[key]),
            )
        done += size
        progress(done, SIZES[key])


def install(root, key, progress=lambda *_: None, *, source=None):
    """Publish only after validating all components. Preserve prior installations."""
    total = SIZES[key]
    root = Path(root)
    dest = root / ("faster-whisper-" + key)
    with _lock:
        root.mkdir(parents=True, exist_ok=True)
        if not _safe(dest) or (dest.exists() and not dest.is_dir()):
            raise ValueError("Проверьте папку установки Whisper.")
        if valid(root, key, full=True):
            progress(total, total)
            return dest
        progress(0, total)
        with tempfile.TemporaryDirectory(dir=root, prefix="whisper-import-") as tmp:
            if source is None:
                stage = root / ("." + dest.name + "-download")
                _download(stage, key, progress)
            else:
                stage = Path(tmp) / dest.name
                stage.mkdir()
                _copy_zip(source, stage, key, progress)
            if not _check(stage, key, True):
                raise ValueError("Проверка SHA-256 Whisper не пройдена.")
            _publish(stage, dest)
    return dest


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("key", choices=FILES)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--zip", type=Path)
    group.add_argument("--download", action="store_true")
    args = parser.parse_args()
    origin = "ZIP" if args.zip else "Hugging Face"
    print(f"{origin} · MIT · {SIZES[args.key] / 1e6:.1f} МБ", flush=True)

    def progress(done, total):
        print(f"\r{done / total:.1%}", end="", flush=True)

    install(args.models, args.key, progress, source=args.zip)
    print(" · SHA-256 OK")


if __name__ == "__main__":
    main()
