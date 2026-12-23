"""Compare the project's modules inside the frozen PYZ with the current sources."""

import marshal
from pathlib import Path
from types import CodeType
from PyInstaller.archive.readers import CArchiveReader


def stable(code):
    if isinstance(code, CodeType):
        return (
            code.co_code,
            code.co_names,
            code.co_varnames,
            tuple(map(stable, code.co_consts)),
        )
    return code


def verify_package(root):
    from PyInstaller.utils.win32.winmanifest import read_manifest_from_executable
    from xml.etree import ElementTree

    exe = root / "dist/AKI/AKI.exe"
    import win32api
    from resources import version

    data = win32api.GetFileVersionInfo(str(exe), "\\")
    major, minor, patch = map(int, version(root).split("."))
    if (
        data["FileVersionMS"] != (major << 16) | minor
        or data["FileVersionLS"] != patch << 16
    ):
        raise RuntimeError("File version mismatch")
    from pymorphy3_dicts_ru import get_path

    for source in Path(get_path()).iterdir():
        packed = exe.parent / "_internal/pymorphy3_dicts_ru/data" / source.name
        if source.is_file() and (
            not packed.is_file() or packed.read_bytes() != source.read_bytes()
        ):
            raise RuntimeError(
                "Russian dictionary data missing or corrupt: " + source.name
            )
    for package in (
        "media/control",
        "foundation",
        "foundation/collections",
        "storage/streams",
    ):
        if not (
            exe.parent / "_internal/winrt/windows" / package / "_table.pywinrt"
        ).is_file():
            raise RuntimeError("Missing WinRT projection: " + package)
    manifest = ElementTree.fromstring(read_manifest_from_executable(str(exe)))
    if (
        manifest.findtext(".//{*}activeCodePage") != "UTF-8"
        or manifest.find(".//{*}requestedExecutionLevel").get("level") != "asInvoker"
    ):
        raise RuntimeError("Missing UTF-8 / asInvoker application manifest")
    arc = CArchiveReader(str(exe))
    pyz = arc.open_embedded_archive("PYZ.pyz")
    bad = []
    entrypoint = root / "main.py"
    if stable(marshal.loads(arc.extract("main"))) != stable(
        compile(entrypoint.read_bytes(), str(entrypoint), "exec")
    ):
        bad.append("main")
    if (root / "aki" / "phone.html").read_bytes() != (
        root / "dist/AKI/_internal/aki/phone.html"
    ).read_bytes():
        bad.append("phone.html")
    for p in sorted((root / "aki").rglob("*.py")):
        name = ".".join(p.relative_to(root).with_suffix("").parts).removesuffix(".__init__")
        if stable(pyz.extract(name)) != stable(compile(p.read_bytes(), str(p), "exec")):
            bad.append(name)
    if bad:
        raise RuntimeError("Outdated frozen modules: " + ", ".join(bad))
    print("All AKI modules match the source tree.")


if __name__ == "__main__":
    verify_package(Path(__file__).resolve().parent.parent)
