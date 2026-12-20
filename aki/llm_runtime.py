"""Own the native CPU model in a disposable process. Never run commands there."""

import multiprocessing
import time

import psutil

from .models import digest

LOAD_TIMEOUT = 120
FIRST_TOKEN_TIMEOUT = 90
STALL_TIMEOUT = 45
REPLY_TIMEOUT = 300
MEMORY = "Недостаточно оперативной памяти. Закройте другие приложения, включите экономичный режим или выберите Qwen3 1.7B."
CRASH = "Движок llama.cpp неожиданно завершился. Проверьте свободную память и установку AKI x64, затем повторите запрос."


class ModelError(ValueError):
    """Actionable, non-sensitive diagnostic suitable for the desktop."""


def check_memory(size):
    # Reserve a small minimum for context and CPU buffers in addition to the GGUF.
    available = psutil.virtual_memory().available
    minimum = size + 256 * 1024**2
    if available < minimum:
        raise ModelError(
            f"Недостаточно ОЗУ. Свободно {available / 1024**3:.1f} ГБ, "
            f"для запуска нужно около {minimum / 1024**3:.1f} ГБ. "
            "Закройте другие приложения или выберите меньшую модель."
        )


def failure(exc, phase):
    text = str(exc).lower()
    if (
        isinstance(exc, MemoryError)
        or getattr(exc, "winerror", 0) in (8, 14, 1455)
        or any(
            word in text
            for word in (
                "bad_alloc",
                "out of memory",
                "cannot allocate",
                "failed to allocate",
                "not enough memory",
            )
        )
    ):
        return MEMORY
    if phase == "file":
        return "Не удаётся прочитать GGUF. Проверьте папку моделей и доступ к файлу."
    if phase == "import":
        return "Не загрузилась библиотека llama.cpp. Восстановите полную сборку AKI x64 или установите зависимости из requirements-win311.txt."
    if phase == "load":
        return "Не удалось загрузить GGUF в llama.cpp. Проверьте файл в «Моделях ИИ», свободную память и режим работы."
    if "context" in text or "tokens" in text:
        return "Текст не помещается в контекст модели. Сократите запрос или очистите диалог."
    return "Ошибка генерации llama.cpp. Выгрузите модель из памяти и повторите короткий запрос."


def _worker(pipe, path, sha, options):
    phase = "file"
    model = None
    try:
        if digest(path) != sha:
            pipe.send(
                (
                    "error",
                    "SHA-256 GGUF не совпадает. Нажмите «Проверить», затем «Восстановить» в «Моделях ИИ».",
                )
            )
            return
        phase = "import"
        pipe.send(("status", "Запускаю llama.cpp"))
        from llama_cpp import Llama

        phase = "load"
        pipe.send(("status", "Загружаю модель"))
        model = Llama(model_path=str(path), **options)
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
            pipe.send(("error", failure(exc, phase)))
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
        ctx = multiprocessing.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(
            target=_worker, args=(child, path, sha, options), daemon=True
        )
        try:
            self.process.start()
            child.close()
            self.engine.state("Проверяю GGUF")
            deadline = time.monotonic() + LOAD_TIMEOUT
            while True:
                kind, value = self._read(deadline, "загрузке модели")
                if kind == "ready":
                    break
                if kind != "status":
                    raise ModelError(CRASH)
                self.engine.state(value)
        except BaseException:
            child.close()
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

    def _read(self, deadline, stage):
        while True:
            if self.engine.cancelled():
                raise InterruptedError()
            if time.monotonic() >= deadline:
                raise ModelError(
                    f"Истекло время ожидания при {stage}. Движок остановлен. Сократите запрос или выберите меньшую модель и повторите."
                )
            try:
                if self.pipe.poll(0.05):
                    kind, data = self.pipe.recv()
                    if kind == "error":
                        raise ModelError(data)
                    return kind, data
            except (EOFError, OSError) as exc:
                raise ModelError(CRASH) from exc

    def create_chat_completion(self, **args):
        self.engine.state("Готовлю ответ")
        try:
            self.pipe.send(args)
        except (EOFError, OSError) as exc:
            raise ModelError(CRASH) from exc
        if args["stream"]:
            return self._stream()
        kind, answer = self._read(
            time.monotonic() + FIRST_TOKEN_TIMEOUT, "генерации ответа"
        )
        if kind != "answer":
            raise ModelError(CRASH)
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
                raise ModelError(CRASH)
            limit = STALL_TIMEOUT
            yield {"choices": [{"delta": {"content": text}}]}
