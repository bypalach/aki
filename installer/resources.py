"""Generate an inspectable Windows VERSIONINFO from the project's release number."""

import tomllib
from xml.etree import ElementTree


def version(root):
    spec = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))
    return spec["project"]["version"]


def version_file(root):
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        VSVersionInfo,
        StringFileInfo,
        StringTable,
        StringStruct,
        VarStruct,
        VarFileInfo,
        load_version_info_from_text_file,
    )

    release = version(root)
    manifest = ElementTree.parse(root / "installer/AKI.manifest")
    if manifest.find(".//{*}assemblyIdentity").get("version") != release + ".0":
        raise ValueError("Manifest release number does not match pyproject.toml")
    fields = {
        "FileDescription": "AKI • Персональный голосовой помощник",
        "FileVersion": release + ".0",
        "InternalName": "AKI",
        "OriginalFilename": "AKI.exe",
        "ProductName": "AKI",
        "ProductVersion": release,
    }
    parts = (*map(int, release.split(".")), 0)
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=parts, prodvers=parts),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "041904B0", [StringStruct(k, v) for k, v in fields.items()]
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [0x419, 1200])]),
        ],
    )
    target = root / "build/AKI.version.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text(str(info), encoding="utf-8")
    if load_version_info_from_text_file(target).toRaw() != info.toRaw():
        raise ValueError("Could not read generated version information")
    return target


def project_modules(root):
    """Return all project modules, regardless of the current import search path."""
    for path in sorted((root / "aki").rglob("*.py")):
        module = ".".join(path.relative_to(root).with_suffix("").parts)
        yield module.removesuffix(".__init__")
