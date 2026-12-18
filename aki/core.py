"""Only registered skills may run. All origins use the same permission boundary."""

from dataclasses import dataclass
from datetime import datetime
import re, threading
from .storage import SECRET
from .conversation import Conversation

WAKE = re.compile(r"^(?:(?:эй|слушай)[, !]+)?(?:аки|aki|а ки|акки)(?:[ ,.!?]+|$)", re.I)


def clean(s):
    return " ".join(s.strip(" ,.!?").lower().replace("ё", "е").split())


def activate(s, manual=False, free=False):
    s = s.strip()
    if not (manual or free or WAKE.match(s)):
        return ""
    return WAKE.sub("", s, 1).strip()


@dataclass(frozen=True)
class Skill:
    name: str
    pattern: re.Pattern
    fn: object
    level: int
    remote: bool
    example: str


class Engine:
    def __init__(self, db, confirm=lambda *a: False):
        self.db = db
        self.confirm = confirm
        self.skills = {}
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.sleeping = False
        self.context = ""
        self.chat = Conversation(db)
        self.stop = lambda: None
        self.mute = lambda: None
        self.ai = None
        self.state = lambda state: None
        self.register(
            "time",
            r"(?:подскажи |скажи )?(?:пожалуйста )?(?:который час|сколько (?:сейчас )?времени|время)",
            lambda m: datetime.now().strftime("%H:%M"),
            "Который час?",
        )
        self.register(
            "date",
            r"какое сегодня число|дата|какая сегодня дата|сегодняшняя дата",
            lambda m: datetime.now().strftime("%d.%m.%Y"),
            "Какая сегодня дата?",
        )
        self.register(
            "sleep",
            "усни|спи|засыпай",
            lambda m: self.sleep(True),
            "Усни",
            remote=False,
        )
        self.register(
            "wake",
            "проснись|пробудись",
            lambda m: self.sleep(False),
            "Аки, проснись",
            remote=False,
        )
        self.register(
            "silence",
            "замолчи|тихо|хватит говорить",
            lambda m: self.stop() or "",
            "Замолчи",
        )
        self.register(
            "mute_mic",
            "отключи микрофон|выключи микрофон",
            lambda m: self.mute() or "Микрофон отключён.",
            "Отключи микрофон",
            remote=False,
        )
        self.register(
            "quiet",
            "(не беспокоить|включи уведомления)",
            self.quiet,
            "Не беспокоить",
            remote=False,
        )

    def capture_screen(self):
        from PIL import ImageGrab

        return ImageGrab.grab()

    def quiet(self, m):
        quiet = m[1] == "не беспокоить"
        self.db.set("quiet", quiet)
        return "Уведомления отключены." if quiet else "Уведомления включены."

    def sleep(self, value):
        self.sleeping = value
        return "Спящий режим." if value else "Слушаю."

    def register(self, name, pattern, fn, example, level=1, remote=True):
        if name in self.skills or level not in (1, 2, 3):
            raise ValueError(name)
        self.skills[name] = Skill(
            name, re.compile(pattern), fn, level, remote and level == 1, example
        )

    def match(self, s):
        s = clean(activate(s, True))
        s = re.sub(r"^(?:теперь |пожалуйста[, ]+|можешь |давай )+", "", s)
        s = re.sub(r"[, ]+пожалуйста$", "", s)
        for sk in tuple(self.skills.values()):
            if m := sk.pattern.fullmatch(s):
                return sk, m
        return None, None

    def run(self, s, source="local", depth=0):
        if source not in ("local", "voice", "phone", "model"):
            return "Отказано."
        if not s.strip() or len(s) > 4096 or depth > 2:
            return "Уточните команду."
        if SECRET.search(s):
            return "Не обрабатываю возможные секреты."
        with self.lock:
            if depth == 0:
                self.cancel.clear()
            s = activate(s, True)
            if self.sleeping and clean(s) not in ("проснись", "пробудись"):
                return ""
            parts = (
                re.split(
                    r"(?:,\s*(?:и )?| и (?:затем )?| потом | затем )(?=(?:открой|запусти|сделай|поставь|закрой|выключи|включи|найди|установи|перезагрузи|зайди)\b)",
                    s,
                    flags=re.I,
                )
                if not re.match(
                    "(?:напечатай|введи текст|скопируй в буфер|запомни|напиши|запиши|заметка|скажи|прочитай|найди|поищи|напомни)",
                    s,
                    re.I,
                )
                else [s]
            )
            if len(parts) > 1:
                first, _ = self.match(parts[0])
                if not first or first.name in (
                    "note",
                    "task",
                    "appointment",
                    "read_aloud",
                    "dictate",
                    "clipwrite",
                    "remember",
                    "timer",
                    "search",
                    "digest",
                    "wiki",
                ):
                    parts = [s]
            if len(parts) > 10:
                return "Слишком много действий."
            replies = []
            for part in parts:
                if self.cancel.is_set():
                    if not replies or replies[-1] != "Отменено.":
                        replies.append("Отменено.")
                    break
                replies.append(self.single(part, source, depth))
            return "\n".join(filter(None, replies))

    def single(self, s, source, depth):
        sk, m = self.match(s)
        name = sk.name if sk else "unknown"
        status = "отказ"
        try:
            if not sk:
                if source in ("local", "voice") and not depth and self.ai:
                    self.state("Обработка")
                    result = self.ai(s)
                    name = "dialog"
                    status = "ответ"
                    return result
                return "Уточните команду."
            if (
                source == "phone"
                and not sk.remote
                or source == "model"
                and name not in ("time", "date", "status", "youtube", "media", "volume")
            ):
                return "Недоступно из этого источника."
            target = None
            detail = s
            if (
                name in ("keys", "window", "dictate", "named")
                and getattr(self.desktop, "needs_focus", False) is True
            ):
                from .control import target_window, focus

                target = target_window(m[2] if name == "named" else "")
                detail += "\nОкно • " + target[1][:150]
                if name == "dictate":
                    detail += "\nТекст заменит содержимое буфера обмена."
            if (sk.level > 1 or source == "model") and not self.confirm(
                sk.level, detail
            ):
                return "Отменено."
            if self.cancel.is_set():
                return "Отменено."
            if target:
                focus(target)
            self.state("Выполнение")
            if name in (
                "dictate",
                "clipwrite",
                "remember",
                "note",
                "task",
                "read_aloud",
            ):
                # Retain the original spelling and punctuation for user-authored content.
                original = " ".join(s.split())
                pos = original.lower().replace("ё", "е").find(m[0])
                if pos >= 0:
                    restored = re.fullmatch(sk.pattern.pattern, original[pos:], re.I)
                    if restored:
                        m = restored
            result = sk.fn(m) if name != "scenario" else sk.fn(m, source, depth)
            status = (
                "частично"
                if name == "scenario" and "Не удалось" in result
                else "готово"
            )
            return result
        except InterruptedError:
            status = "отменено"
            return "Отменено."
        except Exception as e:
            status = type(e).__name__
            return "Не удалось выполнить. " + (
                str(e)[:220]
                if isinstance(e, (ValueError, RuntimeError, FileNotFoundError))
                else status
            )
        finally:
            self.db.add("event", f"{source} · {name} · {status}")
