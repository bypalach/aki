"""Pinned model catalog and resumable, atomic installation."""

from dataclasses import dataclass
import hashlib, os, shutil, tempfile, zipfile, threading, time
from .asr_manifest import FILES, GIGA_PACKAGE
from pathlib import Path
import requests as requests  # compatibility for clients patching the transport
from .transfers import download as download, fetch
from .sources import urls_for


@dataclass(frozen=True)
class Model:
    file: str
    size: int
    sha: str
    url: str
    license: str = "Apache-2.0"


BASE = "https://alphacephei.com/vosk/models/vosk-model-"
CAT = {
    "Речь RU": Model(
        "vosk-model-small-ru-0.22",
        46236750,
        "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4",
        BASE + "small-ru-0.22.zip",
    ),
    "Диктор": Model(
        "wespeaker_en_voxceleb_resnet34.onnx",
        26534404,
        "6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx",
    ),
    "Silero VAD": Model(
        "vad.onnx",
        2204103,
        "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
        "https://raw.githubusercontent.com/snakers4/silero-vad/57053ec6ef95ab4704d380e3ff5b98c2f093586c/src/silero_vad/data/silero_vad.onnx",
        "MIT",
    ),
    "Silero TTS": Model(
        "v4_ru.pt",
        40107184,
        "896ab96347d5bd781ab97959d4fd6885620e5aab52405d3445626eb7c1414b00",
        "https://models.silero.ai/models/tts/ru/v4_ru.pt",
        "CC BY-NC-SA 4.0",
    ),
    "Диктор Vosk": Model(
        "vosk-model-spk-0.4",
        13869103,
        "a74d8f51144484813e16af689bb0f916b7a111e2347f467c4933c1166097b5a7",
        BASE + "spk-0.4.zip",
    ),
}
GIGA = "GigaAM v4"
CAT[GIGA] = Model(
    "gigaam-v4",
    166999918,
    "e4221f872c942dd8b552df3c855eb7a7a01ab11893a0aceae7578bef2b5b2b23",
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{GIGA_PACKAGE}.tar.bz2",
    "MIT",
)
CAT["Qwen3 1.7B"] = Model(
    "Qwen3-1.7B-Q8_0.gguf",
    1834426016,
    "061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a",
    "https://huggingface.co/Qwen/Qwen3-1.7B-GGUF/resolve/90862c4b9d2787eaed51d12237eafdfe7c5f6077/Qwen3-1.7B-Q8_0.gguf",
)
CAT["Qwen3 4B"] = Model(
    "Qwen3-4B-Q4_K_M.gguf",
    2497280256,
    "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
    "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
)
CAT["Qwen3 8B"] = Model(
    "Qwen3-8B-Q4_K_M.gguf",
    5027783488,
    "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785",
    "https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/7c41481f57cb95916b40956ab2f0b139b296d974/Qwen3-8B-Q4_K_M.gguf",
)
CAT["Qwen2.5-VL 7B"] = Model(
    "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
    4683072032,
    "9258bf05b12686d097ff3b6b18d968ab393649780aa2b3cd67fec43d50554392",
    "https://huggingface.co/ggml-org/Qwen2.5-VL-7B-Instruct-GGUF/resolve/508edd0afaa66bb9e9f40587acc2184f02daf1f6/Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
)
CAT["Проектор VL"] = Model(
    "mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf",
    853119712,
    "2ddb555391bae966e412deab9e07b58afa18bcc06930ba0f1c78a3695ab9e506",
    "https://huggingface.co/ggml-org/Qwen2.5-VL-7B-Instruct-GGUF/resolve/508edd0afaa66bb9e9f40587acc2184f02daf1f6/mmproj-Qwen2.5-VL-7B-Instruct-Q8_0.gguf",
)


def local_directory(folder):
    """Allow a private folder on a local drive, never redirected network storage."""
    path = Path(folder)
    if not path.is_absolute() or str(path).startswith(("//", chr(92) * 2)):
        raise ValueError("Выберите локальную папку.")
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
            raise ValueError("Для моделей выберите доступный локальный диск.")
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("Выберите папку напрямую, без ссылок.")
    return path


def model_root(db):
    selected = db.get("model_directory", "")
    if selected:
        try:
            folder = local_directory(selected)
            if folder.name == "AKI-models" and folder.is_dir():
                return folder
        except (OSError, ValueError, RuntimeError):
            pass
        db.add("event", "Папка моделей недоступна. Использована стандартная.")
    return db.root / "models"


def prepare_folder(selected):
    path = local_directory(selected)
    if not path.is_dir():
        raise ValueError("Папка не найдена.")
    if path.name != "AKI-models":
        path = local_directory(path / "AKI-models")
    path.mkdir(exist_ok=True)
    with tempfile.TemporaryFile(dir=path):
        pass
    return path


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


SPEECH_PACK = ("Речь RU", "Диктор", "Silero VAD", "Silero TTS")


def valid(root, key, *, full=False):
    """Check sizes for display, all bytes before loading native model data."""
    m = CAT[key]
    dest = Path(root) / m.file
    try:
        if dest.is_symlink():
            return False
        if m.file not in FILES:
            return (
                dest.is_file()
                and dest.stat().st_size == m.size
                and (not full or digest(dest) == m.sha)
            )
        if not dest.is_dir():
            return False
        for name, (size, checksum) in FILES[m.file].items():
            p = dest / name
            if p.is_symlink() or not p.is_file() or p.stat().st_size != size:
                return False
            if full and (
                not p.resolve().is_relative_to(dest.resolve()) or digest(p) != checksum
            ):
                return False
        if full:
            # Vosk auto-detects optional files. Never pass it an unverified extension.
            return {
                p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()
            } == set(FILES[m.file])
        return True
    except OSError:
        return False


_lock = threading.Lock()


def check_ru(root, progress=None):
    """Use the same native decoder as dictation, including Windows path handling."""
    from .voice import Recognizer

    if callback := getattr(progress, "notice", None):
        callback("Проверка запуска Vosk")
    try:
        decoder = Recognizer(Path(root)).decoder(False)
        decoder.AcceptWaveform(bytes(3200))
        decoder.FinalResult()
    except (ImportError, OSError) as exc:
        raise ValueError(
            "Речь RU • не удалось загрузить библиотеку Vosk. Восстановите AKI из полного комплекта x64."
        ) from exc
    except MemoryError as exc:
        raise ValueError(
            "Речь RU • не хватает памяти для запуска Vosk. Закройте другие программы и повторите."
        ) from exc
    except ValueError as exc:
        raise ValueError(f"Речь RU • проверка Vosk. {exc}") from exc
    except Exception as exc:
        raise ValueError(
            "Речь RU • Vosk не смог открыть проверенную модель. Проверьте доступ к папке моделей и повторите."
        ) from exc


def _publish(stage, dest):
    """Move a verified directory or file into place, restoring it on failure."""
    backup = dest.with_name(f"{dest.name}.damaged-{time.time_ns()}")
    if dest.exists():
        dest.rename(backup)
    try:
        stage.replace(dest)
    except OSError:
        if backup.exists() and not dest.exists():
            backup.rename(dest)
        raise


def install(root, key, progress=lambda *_: None, *, source=None):
    """Optional direct import of an original Vosk ZIP, never an arbitrary archive."""
    if key == GIGA:
        from .giga_pack import install_archive

        return install_archive(root, source=source, progress=progress)
    with _lock:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        m = CAT[key]
        dest = root / m.file
        if source is not None:
            source = Path(source)
            local_directory(source.parent)
            if (
                key not in ("Речь RU", "Диктор Vosk")
                or source.is_symlink()
                or not source.is_file()
                or dest.resolve() in source.resolve().parents
                or source.stat().st_size != m.size
                or digest(source) != m.sha
            ):
                raise ValueError("Нужен полный оригинальный ZIP Vosk из каталога AKI.")
        if valid(root, key, full=True):
            if key == "Речь RU":
                check_ru(root, progress)
            progress(m.size, m.size)
            return dest
        if dest.is_symlink() or (dest.is_dir() and m.file not in FILES):
            raise ValueError(
                "Проверьте путь модели. Папки и ссылки не перезаписываются."
            )
        archive = m.file in FILES
        path = dest.with_name(m.file + ".zip") if archive else dest
        if source is not None:
            path = source
        elif path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Проверьте путь модели. Ссылки и папки не заменяются.")
        elif not (archive and path.is_file() and digest(path) == m.sha):
            try:
                fetch(urls_for(key, m), path, m.size, m.sha, progress)
            except PermissionError as exc:
                raise ValueError(
                    "Загрузка • нет доступа на запись. Выберите доступную папку моделей."
                ) from exc
            except OSError as exc:
                raise ValueError(
                    "Загрузка • не удалось сохранить файл. Проверьте место и права на диске моделей."
                ) from exc
        if archive:
            if callback := getattr(progress, "notice", None):
                callback("Распаковка и проверка файлов")
            unpacked = sum(item[0] for item in FILES[m.file].values())
            if shutil.disk_usage(root).free < unpacked:
                raise ValueError(
                    "Недостаточно места для распаковки. Проверенный архив оставлен на диске."
                )
            try:
                with (
                    tempfile.TemporaryDirectory(dir=root) as temp,
                    zipfile.ZipFile(path) as z,
                ):
                    # Only extract known relative paths from the pinned archive.
                    for name in FILES[m.file]:
                        z.extract(f"{m.file}/{name}", temp)
                    if not valid(temp, key, full=True):
                        raise ValueError(
                            "Ошибка целостности распакованной модели. Повторите установку."
                        )
                    _publish(Path(temp) / m.file, dest)
            except (zipfile.BadZipFile, KeyError, EOFError) as exc:
                raise ValueError(
                    "Распаковка • ZIP повреждён или неполон. Повторите загрузку."
                ) from exc
            except OSError as exc:
                raise ValueError(
                    "Распаковка • проверьте место на диске, права на папку моделей и закройте другие копии AKI."
                ) from exc
            if source is None:
                path.unlink(missing_ok=True)
            if key == "Речь RU":
                check_ru(root, progress)
            progress(m.size, m.size)
        return dest


def import_gguf(root, source, progress=lambda *_: None):
    """Install an already downloaded, pinned GGUF without loading it or going online.

    The picker may return a renamed file. Identify candidates by size and require
    SHA-256 to match exactly before moving the staged bytes into the model folder.
    """
    source = Path(source)
    if source.suffix.lower() != ".gguf" or not source.name:
        raise ValueError("Выберите файл модели GGUF из каталога AKI.")
    local_directory(source.parent)
    if source.is_symlink() or not source.is_file():
        raise ValueError("Укажите сам файл GGUF без ссылок.")
    size = source.stat().st_size
    candidates = [
        (name, m)
        for name, m in CAT.items()
        if m.file.endswith(".gguf") and m.size == size
    ]
    if len(candidates) != 1:
        raise ValueError(
            "Неизвестный размер GGUF. Проверьте модель и полноту загрузки."
        )
    key, model = candidates[0]
    with _lock:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        dest = root / model.file
        if dest.is_symlink() or (dest.exists() and not dest.is_file()):
            raise ValueError("Ссылки и папки в каталоге моделей не заменяются.")
        inplace = dest.exists() and dest.samefile(source)
        progress(0, size)
        with tempfile.TemporaryDirectory(dir=root, prefix="gguf-import-") as tmp:
            stage = Path(tmp) / model.file
            if not inplace and shutil.disk_usage(tmp).free < size:
                raise ValueError(
                    f"Для импорта освободите {size / 1e9:.2f} ГБ на диске моделей."
                )
            from contextlib import nullcontext

            checksum = hashlib.sha256()
            count = 0
            with (
                source.open("rb") as read,
                nullcontext() if inplace else stage.open("xb") as write,
            ):
                for chunk in iter(lambda: read.read(1024 * 1024), b""):
                    count += len(chunk)
                    if count > size:
                        raise ValueError("Размер GGUF изменился во время чтения.")
                    checksum.update(chunk)
                    if write is not None:
                        write.write(chunk)
                    progress(count, size)
            if count != size or checksum.hexdigest() != model.sha:
                raise ValueError(
                    "SHA-256 не совпадает. Нужен исходный GGUF из каталога AKI."
                )
            if inplace or valid(root, key, full=True):
                return key
            progress(size, size)
            _publish(stage, dest)
        return key
