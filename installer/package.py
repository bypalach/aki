"""Create a complete portable package and a source-only archive. Never publish."""

import argparse
import hashlib
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(ROOT))
DIST = ROOT / "dist"
DOCS = ("README.md", "PROGRESS.md", "CHANGELOG.md", "HANDOFF.md", "PROMPT-RU.txt")
SOURCE = (
    ".github/workflows/windows.yml",
    ".gitignore",
    ".gitattributes",
    "pyproject.toml",
    "requirements-win311.txt",
    "main.py",
    "aki/*.py",
    "aki/speech/*.py",
    "aki/phone.html",
    "tests/*.py",
    "checks/*.py",
    "handoff/*.py",
    "handoff/diagnostics/*.txt",
    "handoff/diagnostics/*.sha256",
    "installer/*.py",
    "installer/*.ps1",
    "installer/*.iss",
    "installer/aki.ico",
    "installer/AKI.manifest",
    "licenses/*",
)


def documents():
    return (
        *DOCS,
        "docs/*.md",
        "docs/*.png",
        "docs/*.pdf",
        "docs/*.tsv",
        "examples/*.json",
    )


def items(root, patterns):
    for pattern in patterns:
        for p in sorted(root.glob(pattern)):
            if p.is_file():
                if p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
                    raise ValueError(f"Link not allowed in package: {p.name}")
                yield p, p.relative_to(root).as_posix()


# The portable archive includes the entire frozen tree. Reject accidental
# model downloads, per-user state and private key material before publishing.
PRIVATE_SUFFIXES = (
    ".gguf",
    ".onnx",
    ".pt",
    ".pth",
    ".safetensors",
    ".mdl",
    ".tar.bz2",
    ".pem",
    ".key",
    ".pfx",
    ".p12",
    ".env",
    ".dpapi",
    ".wav",
    ".part",
    ".db",
    ".db-shm",
    ".db-wal",
    ".db-journal",
    ".sqlite",
    ".sqlite3",
)


def excluded(name):
    folded = name.casefold()
    return folded != "_internal/certifi/cacert.pem" and (
        folded.endswith(PRIVATE_SUFFIXES)
        or folded.rsplit("/", 1)[-1] == "aki-voice-ru.zip"
    )


def archive(path, entries, *, portable=False):
    temp = path.with_suffix(".zip.part")
    names = set()
    try:
        with zipfile.ZipFile(
            temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as z:
            for file, name in entries:
                allowed_voice = False
                if portable and name == "offline/v4_ru.pt":
                    from aki.models import valid

                    allowed_voice = (
                        valid(file.parent, "Silero TTS", full=True)
                        and file.name == "v4_ru.pt"
                    )
                if name.casefold() in names or (excluded(name) and not allowed_voice):
                    raise ValueError(f"Unexpected archive entry {name}")
                names.add(name.casefold())
                z.write(file, "AKI/" + name)
        with zipfile.ZipFile(temp) as z:
            error = z.testzip()
            if error or not z.namelist():
                raise ValueError(f"ZIP integrity check failed on {error}")
        temp.replace(path)
        print(
            "Verified",
            path.name,
            len(names),
            "files",
            path.stat().st_size,
            "bytes",
            flush=True,
        )
    finally:
        temp.unlink(missing_ok=True)


def write_hashes(path, files):
    lines = []
    for file in sorted(files):
        with file.open("rb") as f:
            checksum = hashlib.file_digest(f, "sha256").hexdigest()
        lines.append(f"{checksum}  {file.name}\n")
    path.write_text("".join(lines), encoding="utf-8")


def verifier(path, entries):
    """Create a standalone, read-only checker for a particular Windows build."""
    template = (ROOT / "installer/verify-files.ps1").read_text(encoding="utf-8")
    release = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    files = {}
    for file, name in entries:
        if (
            not name
            or name.startswith("/")
            or ".." in name.split("/")
            or any(c in name for c in "\\:'\t\r\n\0")
            or name.casefold() in files
        ):
            raise ValueError(f"Unexpected path in verifier: {name!r}")
        with file.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        files[name.casefold()] = f"{sha}  {name}"
    if "aki.exe" not in files or template.count("@@FILE_HASHES@@") != 1:
        raise ValueError("Missing AKI executable or script template")
    content = "\n".join(files[name] for name in sorted(files))
    script = template.replace("@@VERSION@@", release).replace(
        "@@FILE_HASHES@@", content
    )
    # Windows PowerShell 5.1 uses a non-Unicode code page without a BOM.
    path.write_text(script, encoding="utf-8-sig", newline="\r\n")


def build(dest, source_only=False):
    dest.mkdir(parents=True, exist_ok=True)
    docs = list(items(ROOT, documents()))
    source = dest / "AKI-source.zip"
    archive(source, [*docs, *items(ROOT, SOURCE)])
    if source_only:
        return
    installation = DIST / "AKI"
    for rel in (
        "AKI.exe",
        "_internal/aki/phone.html",
        "licenses/NOTICE.txt",
        "offline/v4_ru.pt",
    ):
        if not (installation / rel).is_file():
            raise FileNotFoundError(rel)
    setup = DIST / "AKI-Setup.exe"
    if not setup.is_file():
        raise FileNotFoundError(setup.name)
    portable = dest / "AKI-portable-x64.zip"
    entries = [*docs, *items(installation, ("**/*",))]
    archive(portable, entries, portable=True)
    script = dest / "AKI-Check.ps1"
    verifier(script, entries)
    write_hashes(dest / "SHA256SUMS.txt", [setup, portable, source, script])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=DIST)
    p.add_argument("--source-only", action="store_true")
    options = p.parse_args()
    build(options.output, options.source_only)
