"""Own the native CPU model in a disposable process. Never run commands there."""

import ctypes
import errno
import os
import sys
import struct
import multiprocessing
import time

import psutil

from .models import digest
from .diagnostics import trace

LOAD_TIMEOUT = 120
FIRST_TOKEN_TIMEOUT = 90
STALL_TIMEOUT = 45
REPLY_TIMEOUT = 300
MEMORY = "Недостаточно оперативной памяти. Закройте другие приложения, включите экономичный режим или выберите Qwen3 1.7B."
CRASH = "Движок llama.cpp неожиданно завершился. Проверьте свободную память и установку AKI x64, затем повторите запрос."


class ModelError(ValueError):
    """A public instruction and an allowlisted diagnostic code."""

    def __init__(self, message, code="AI_FAILED"):
        super().__init__(message)
        self.code = code


def check_memory(size):
    available = psutil.virtual_memory().available
    minimum = size + 256 * 1024**2
    if available < minimum:
        raise ModelError(
            f"Недостаточно ОЗУ. Свободно {available / 1024**3:.1f} ГБ, "
            f"для запуска нужно около {minimum / 1024**3:.1f} ГБ. "
            "Закройте другие приложения или выберите меньшую модель.",
            "AI_RAM",
        )


INSTRUCTIONS = {
    "AI_RAM": MEMORY,
    "AI_READ": "Не удаётся прочитать GGUF. Проверьте доступ к папке моделей и наличие файла на локальном диске.",
    "AI_FORMAT": "Версия GGUF, архитектура или тип тензоров не поддерживаются. Обновите AKI и выберите Qwen3 из её каталога.",
    "AI_IMPORT": "Не загрузилась библиотека llama.cpp. Восстановите полную сборку AKI x64 и компоненты Visual C++ x64.",
    "AI_SPAWN": "Не запустился отдельный процесс llama.cpp. Проверьте разрешение на запуск AKI.exe и восстановите установку.",
    "AI_STDIO": "Не удалось открыть служебные потоки llama.cpp. Перезапустите AKI из полной установки.",
    "AI_CONTEXT": "Не удалось создать контекст модели. Включите экономичный режим или выберите Qwen3 1.7B.",
    "AI_CPU": "Недоступна инструкция процессора для llama.cpp. Для чата и зрения в этой сборке Windows нужен AVX2. Проверьте поддержку AVX2 процессором и виртуальной машиной. Локальные команды доступны без Qwen.",
    "AI_LOAD": "SHA-256 GGUF совпадает, но llama.cpp не сообщила причину отказа. Попробуйте экономичный режим и сохраните диагностику в журнале.",
    "AI_EXIT": CRASH,
    "AI_FAILED": "Ошибка генерации llama.cpp. Выгрузите модель из памяти и повторите короткий запрос.",
}


def check_cpu():
    """Keep the packaged AVX2 library out of unsupported Windows processes."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # Windows 11 PF_AVX2_INSTRUCTIONS_AVAILABLE. This queries the OS
        # feature mask, including restrictions imposed by a virtual machine.
        if not ctypes.windll.kernel32.IsProcessorFeaturePresent(40):
            raise ModelError(INSTRUCTIONS["AI_CPU"], "AI_CPU")


def native_reason(text):
    text = text.lower()
    for code, markers in (
        ("AI_CPU", ("illegal instruction", "0xc000001d")),
        (
            "AI_RAM",
            (
                "bad_alloc",
                "out of memory",
                "cannot allocate",
                "failed to allocate",
                "not enough memory",
                "paging file",
                "virtualalloc failed",
            ),
        ),
        (
            "AI_FORMAT",
            (
                "unknown model architecture",
                "unsupported model",
                "unsupported version",
                "invalid magic",
                "unknown tensor",
                "unsupported tensor",
                "invalid tensor",
                "unsupported architecture",
                "unknown architecture",
                "unsupported gguf",
                "unsupported quantization",
                "invalid gguf version",
                "unknown pre-tokenizer",
            ),
        ),
        (
            "AI_READ",
            (
                "failed to open",
                "permission denied",
                "access is denied",
                "no such file",
                "cannot open file",
                "input/output error",
            ),
        ),
        (
            "AI_CONTEXT",
            (
                "failed to create context",
                "failed to create llama_context",
                "failed to initialize context",
                "invalid n_ctx",
            ),
        ),
    ):
        if any(m in text for m in markers):
            return code
    return None


def failure(exc, phase, native=None):
    code = native or native_reason(str(exc))
    win = getattr(exc, "winerror", None)
    if code == "AI_CPU" or win in (0xC000001D, -1073741795):
        return ModelError(INSTRUCTIONS["AI_CPU"], "AI_CPU")
    if (
        isinstance(exc, MemoryError)
        or win in (8, 14, 1455)
        or getattr(exc, "errno", None) == errno.ENOMEM
    ):
        code = "AI_RAM"
    elif phase == "stdio" or getattr(exc, "errno", None) == errno.EBADF:
        code = "AI_STDIO"
    elif phase == "import" or win in (126, 127, 193):
        code = "AI_IMPORT"
    elif phase == "process":
        code = "AI_SPAWN"
    elif phase == "file" or isinstance(exc, (FileNotFoundError, PermissionError)):
        code = "AI_READ"
    elif (
        phase == "generate"
        and not code
        and any(s in str(exc).lower() for s in ("context", "tokens"))
    ):
        return ModelError(
            "Текст не помещается в контекст модели. Сократите запрос или очистите диалог.",
            "AI_CONTEXT",
        )
    if not code:
        code = "AI_LOAD" if phase == "load" else "AI_FAILED"
    return ModelError(INSTRUCTIONS[code], code)


def ensure_output():
    """Frozen GUI workers can lack fds 1/2. llama-cpp-python duplicates both."""
    repaired = False
    for fd, name in ((1, "stdout"), (2, "stderr")):
        try:
            os.fstat(fd)
        except OSError:
            sink = os.open(os.devnull, os.O_WRONLY)
            if sink != fd:
                try:
                    os.dup2(sink, fd, inheritable=False)
                finally:
                    os.close(sink)
            repaired = True
        if getattr(sys, name) is None:
            setattr(sys, name, open(fd, "w", encoding="utf-8", closefd=False))
            repaired = True
    return repaired


def load_native(lib, path, options):
    """Capture only a reason code while loading in this single-model worker."""
    callback = lib.llama_log_callback()
    data = ctypes.c_void_p()
    lib.llama_log_get(ctypes.byref(callback), ctypes.byref(data))
    reason = None

    @lib.llama_log_callback
    def classify(level, text, _):
        nonlocal reason
        if level == 3 and text and not reason:
            reason = native_reason(text.decode("utf-8", "replace"))

    lib.llama_log_set(classify, None)
    try:
        return lib.Llama(model_path=str(path), **options)
    except Exception as exc:
        raise failure(exc, "load", reason) from None
    finally:
        lib.llama_log_set(callback, data)


def _worker(pipe, path, sha, options):
    phase = "stdio"
    model = None
    try:
        if ensure_output():
            pipe.send(("status", "AI_REPAIRED"))
        phase = "file"
        if digest(path) != sha:
            raise ModelError(
                "SHA-256 GGUF не совпадает. Нажмите «Проверить», затем «Восстановить» в «Моделях ИИ».",
                "AI_HASH",
            )
        with path.open("rb") as f:
            header = f.read(24)
        # Every supported GGUF chat model contains tensors and metadata.
        if len(header) != 24:
            raise ModelError(INSTRUCTIONS["AI_FORMAT"], "AI_FORMAT")
        magic, version, tensors, fields = struct.unpack("<4sIQQ", header)
        if magic != b"GGUF" or version not in (2, 3) or not tensors or not fields:
            raise ModelError(INSTRUCTIONS["AI_FORMAT"], "AI_FORMAT")
        phase = "import"
        pipe.send(("status", "AI_CHECKED"))
        check_cpu()
        import llama_cpp

        phase = "load"
        pipe.send(("status", "AI_MODEL"))
        model = load_native(llama_cpp, path, options)
        pipe.send(("ready", None))
        phase = "generate"
        while True:
            args = pipe.recv()
            answer = model.create_chat_completion(**args)
            if args["stream"]:
                for part in answer:
                    if part.get("choices"):
                        content = part["choices"][0]["delta"].get("content")
                        if content:
                            pipe.send(("token", content))
                pipe.send(("done", None))
            else:
                pipe.send(("answer", answer["choices"][0]["message"]["content"]))
    except (EOFError, BrokenPipeError):
        return
    except Exception as exc:
        try:
            error = exc if isinstance(exc, ModelError) else failure(exc, phase)
            pipe.send(("error", (error.code, str(error))))
        except OSError:
            pass
    finally:
        pipe.close()
        if model is not None:
            model.close()


class LocalModel:
    """One worker per active model. A timeout or cancellation drops its entire state."""

    def __init__(self, path, sha, engine, **options):
        self.engine = engine
        try:
            ctx = multiprocessing.get_context("spawn")
            self.pipe, child = ctx.Pipe()
            try:
                self.process = ctx.Process(
                    target=_worker, args=(child, path, sha, options), daemon=True
                )
                self.process.start()
            except BaseException:
                self.pipe.close()
                raise
            finally:
                child.close()
        except Exception as exc:
            raise failure(exc, "process") from exc
        try:
            trace(engine.db, "AI_CHECK")
            self.engine.state("Проверяю GGUF")
            deadline = time.monotonic() + LOAD_TIMEOUT
            while True:
                kind, value = self._read(deadline, "загрузке модели")
                if kind == "ready":
                    trace(engine.db, "AI_READY")
                    break
                if kind != "status":
                    raise self.crash()
                trace(engine.db, value)
                if value in ("AI_CHECKED", "AI_MODEL"):
                    self.engine.state(
                        "Запускаю llama.cpp"
                        if value == "AI_CHECKED"
                        else "Загружаю модель"
                    )
        except BaseException:
            self.close()
            raise

    def close(self):
        self.pipe.close()
        if self.process.pid is not None:
            self.process.join(0.25)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(2)
        if not self.process.is_alive():
            self.process.close()

    def crash(self):
        self.process.join(0.1)
        status = (self.process.exitcode or 0) & 0xFFFFFFFF
        code = {
            0xC000001D: "AI_CPU",
            0xC0000017: "AI_RAM",
            0xC000012D: "AI_RAM",
            0xC0000135: "AI_IMPORT",
            0xC0000139: "AI_IMPORT",
            0xC000007B: "AI_IMPORT",
        }.get(status, "AI_EXIT")
        return ModelError(INSTRUCTIONS[code], code)

    def _read(self, deadline, stage):
        while True:
            if self.engine.cancelled():
                raise InterruptedError()
            if time.monotonic() >= deadline:
                raise ModelError(
                    f"Истекло время ожидания при {stage}. Движок остановлен. Сократите запрос или выберите меньшую модель и повторите.",
                    "AI_TIMEOUT",
                )
            try:
                if self.pipe.poll(0.05):
                    kind, data = self.pipe.recv()
                    if kind == "error":
                        code, message = data
                        raise ModelError(message, code)
                    return kind, data
            except (EOFError, OSError) as exc:
                raise self.crash() from exc

    def create_chat_completion(self, **args):
        trace(self.engine.db, "AI_GENERATE")
        self.engine.state("Готовлю ответ")
        try:
            self.pipe.send(args)
        except (EOFError, OSError) as exc:
            raise self.crash() from exc
        if args["stream"]:
            return self._stream()
        kind, answer = self._read(
            time.monotonic() + FIRST_TOKEN_TIMEOUT, "генерации ответа"
        )
        if kind != "answer":
            raise self.crash()
        return {"choices": [{"message": {"content": answer}}]}

    def _stream(self):
        end = time.monotonic() + REPLY_TIMEOUT
        limit = FIRST_TOKEN_TIMEOUT
        while True:
            kind, text = self._read(
                min(end, time.monotonic() + limit), "генерации ответа"
            )
            if kind == "done":
                return
            if kind != "token":
                raise self.crash()
            limit = STALL_TIMEOUT
            yield {"choices": [{"delta": {"content": text}}]}
