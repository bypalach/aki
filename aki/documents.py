"""Read bounded document text as data. Office/PDF parsing runs in a disposable child."""

from pathlib import Path
import io
import multiprocessing
import time
import zipfile
import psutil
from .storage import SECRET

RICH_LIMIT = 16 * 1024**2
TEXT_LIMIT = 128000
CHARS = 8000
EMPTY = "Не нашёл текста. Для скана потребуется распознавание символов."
INVALID = "Не удалось прочитать документ. Проверьте формат и защиту файла."
TOO_LARGE = "Поддерживаются PDF и DOCX до 16 МБ и текст UTF-8 до 128 КБ."
LOCKED = "Документ защищён паролем. AKI не запрашивает пароли."
COSTLY = "Документ слишком сложный. Обработка остановлена."
MESSAGES = {INVALID, TOO_LARGE, LOCKED, EMPTY, COSTLY}


def _pdf(content):
    from pypdf import PdfReader

    with PdfReader(io.BytesIO(content), strict=True) as pdf:
        if pdf.is_encrypted:
            raise ValueError(LOCKED)
        output = ""
        for i in range(min(len(pdf.pages), 12)):
            output += (pdf.pages[i].extract_text() or "")[:CHARS] + "\n"
            if len(output) >= CHARS:
                break
        return output[:CHARS]


def _docx(content):
    from defusedxml.ElementTree import fromstring

    # Only the main XML body is read. No macros, media, relationships or linked resources.
    with zipfile.ZipFile(io.BytesIO(content)) as doc:
        names = doc.namelist()
        if len(names) > 2048 or names.count("word/document.xml") != 1:
            raise ValueError(INVALID)
        member = doc.getinfo("word/document.xml")
        if member.file_size > 4 * 1024**2:
            raise ValueError(TOO_LARGE)
        if member.flag_bits & 1:
            raise ValueError(LOCKED)
        root = fromstring(doc.read(member), forbid_dtd=True)
    ns = root.tag.rsplit("}", 1)[0] + "}"
    if (
        ns
        not in (
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
            "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
        )
        or root.tag != ns + "document"
    ):
        raise ValueError(INVALID)
    output = []
    count = 0
    for p in root.iter(ns + "p"):
        line = "".join((node.text or "") for node in p.iter(ns + "t")).strip()
        if line:
            output.append(line)
            count += len(line) + 1
        if count >= CHARS:
            break
    return "\n".join(output)[:CHARS]


def _reader(filename, pipe):
    try:
        path = Path(filename)
        with path.open("rb") as stream:
            content = stream.read(RICH_LIMIT + 1)
        if len(content) > RICH_LIMIT:
            raise ValueError(TOO_LARGE)
        text = _pdf(content) if path.suffix.lower() == ".pdf" else _docx(content)
        pipe.send_bytes(b"+" + text.encode("utf-8", "replace"))
    except Exception as err:
        # Never return exception text from an untrusted document.
        message = (
            str(err) if type(err) is ValueError and str(err) in MESSAGES else INVALID
        )
        pipe.send_bytes(b"-" + message.encode("utf-8"))
    finally:
        pipe.close()


def _read_separate(path, cancel):
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_reader, args=(str(path), send), daemon=True)
    try:
        process.start()
        send.close()
        deadline = time.monotonic() + 18
        while not receive.poll(0.08):
            if cancel is not None and cancel.is_set():
                raise InterruptedError
            if time.monotonic() >= deadline:
                raise ValueError(COSTLY)
            try:
                if psutil.Process(process.pid).memory_info().rss > 350 * 1024**2:
                    raise ValueError(COSTLY)
            except psutil.NoSuchProcess:
                break
        if not receive.poll(0.2):
            raise ValueError(INVALID)
        data = receive.recv_bytes(4 * CHARS + 1)
        value = data[1:].decode("utf-8", "replace")
        if data[:1] != b"+":
            raise ValueError(value if value in MESSAGES else INVALID)
        return value
    except (EOFError, OSError) as exc:
        raise ValueError(INVALID) from exc
    finally:
        receive.close()
        send.close()
        if process.pid is not None:
            process.join(0.3)
            if process.is_alive():
                process.terminate()
                process.join(2)
            if not process.is_alive():
                process.close()


def read_document(path, cancel=None):
    suffix = path.suffix.lower()
    if suffix in (".pdf", ".docx"):
        if path.stat().st_size > RICH_LIMIT:
            raise ValueError(TOO_LARGE)
        text = _read_separate(path, cancel)
    elif suffix in (".txt", ".md", ".csv"):
        with path.open("rb") as stream:
            data = stream.read(TEXT_LIMIT + 1)
        if len(data) > TEXT_LIMIT:
            raise ValueError(TOO_LARGE)
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Выберите текст в кодировке UTF-8.") from exc
    else:
        raise ValueError("Нужен TXT, MD, CSV, DOCX или PDF.")
    if SECRET.search(text):
        raise ValueError("В документе возможны секреты.")
    if not text.strip():
        raise ValueError(EMPTY)
    return text.strip()
