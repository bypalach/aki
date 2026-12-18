"""Pinned model catalog and resumable, atomic installation."""

from dataclasses import dataclass
import hashlib, shutil, tempfile, zipfile, threading, time
from .asr_manifest import FILES
from pathlib import Path
import requests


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
        "vosk-model-spk-0.4",
        13869103,
        "a74d8f51144484813e16af689bb0f916b7a111e2347f467c4933c1166097b5a7",
        BASE + "spk-0.4.zip",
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
        "CC BY-NC 4.0",
    ),
}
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


def download(url, path, size, sha, progress=lambda *_: None):
    partial = path.with_suffix(path.suffix + ".part")
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        partial.unlink()
        offset = 0
    if shutil.disk_usage(path.parent).free < size - offset:
        raise ValueError("Недостаточно места.")
    if offset < size:
        with requests.get(
            url,
            stream=True,
            headers={"Range": f"bytes={offset}-", "Accept-Encoding": "identity"}
            if offset
            else {},
            timeout=(10, 60),
        ) as r:
            r.raise_for_status()
            if r.status_code == 206:
                if not r.headers.get("Content-Range", "").startswith(
                    f"bytes {offset}-"
                ):
                    raise ValueError("Неверный диапазон.")
            else:
                offset = 0
            with partial.open("ab" if offset else "wb") as f:
                for chunk in r.iter_content(262144):
                    offset += len(chunk)
                    if offset > size:
                        raise ValueError("Превышен размер загрузки.")
                    f.write(chunk)
                    progress(offset, size)
    if offset != size:
        raise ValueError("Загрузка прервана. Повторите для продолжения.")
    if digest(partial) != sha:
        partial.unlink()
        raise ValueError("SHA-256 не совпадает. Файл удалён.")
    partial.replace(path)


_lock = threading.Lock()


def install(root, key, progress=lambda *_: None):
    with _lock:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        m = CAT[key]
        dest = root / m.file
        if valid(root, key, full=True):
            progress(m.size, m.size)
            return dest
        if dest.is_symlink() or (dest.is_dir() and m.file not in FILES):
            raise ValueError(
                "Проверьте путь модели. Папки и ссылки не перезаписываются."
            )
        archive = m.file in FILES
        path = dest.with_name(m.file + ".zip") if archive else dest
        if not (archive and path.is_file() and digest(path) == m.sha):
            download(m.url, path, m.size, m.sha, progress)
        if archive:
            unpacked = sum(item[0] for item in FILES[m.file].values())
            if shutil.disk_usage(root).free < unpacked:
                raise ValueError(
                    "Недостаточно места для распаковки. Проверенный архив оставлен на диске."
                )
            with (
                tempfile.TemporaryDirectory(dir=root) as temp,
                zipfile.ZipFile(path) as z,
            ):
                # Only extract known relative paths from the pinned archive.
                for name in FILES[m.file]:
                    z.extract(f"{m.file}/{name}", temp)
                if not valid(temp, key, full=True):
                    raise ValueError("Ошибка целостности распакованной модели.")
                backup = dest.with_name(f"{m.file}.damaged-{time.time_ns()}")
                if dest.exists():
                    dest.rename(backup)
                try:
                    (Path(temp) / m.file).rename(dest)
                except OSError:
                    if backup.exists() and not dest.exists():
                        backup.rename(dest)
                    raise
            path.unlink()
        return dest
