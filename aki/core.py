"""Only registered skills may run. All origins use the same permission boundary."""

from dataclasses import dataclass
from datetime import datetime
import re, threading, time
from .storage import SECRET
from .conversation import Conversation
from .diagnostics import trace
from .dialogue import Dialogue, spoken_request, voice_part

WAKE = re.compile(r"^(?:(?:эй|слушай)[, !]+)?(?:аки|aki|а ки|акки)(?:[ ,.!?]+|$)", re.I)


CHAIN_VOICE = {
    "channel",
    "video_by_date",
    "app",
    "youtube",
    "media",
    "sound",
    "volume",
    "brightness",
}
CHAIN = CHAIN_VOICE | {
    "window",
    "power",
    "keys",
    "time",
    "date",
    "status",
    "monitor",
    "mute_mic",
    "sleep",
    "wake",
    "eco",
    "quiet",
    "hello",
    "scenario",
}
BOUNDARY = re.compile(
    r"(?P<join>,\s*(?:и )?| и (?:затем )?| потом | затем )(?=(?:открой|запусти|сделай|поставь|закрой|выключи|включи|найди|установи|перезагрузи|зайди|зайти|покажи|скажи|запиши|напомни|добавь|прочитай|отправь|напечатай|посчитай|усни)\b)"
    r"|(?P<gap> )(?=(?:зайти на канал|зайди на канал|включи последний|открой|запусти|сделай|поставь|установи)\b)",
    re.I,
)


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
    prepare: object = None


class Clarify(ValueError):
    """An unresolved, non-executed intent. Stop any dependent steps."""


class Engine:
    def __init__(self, db, confirm=lambda *a: False):
        self.db = db
        self.confirm = confirm
        self.skills = {}
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self._permit = None
        self.sleeping = False
        self.dialogue = Dialogue()
        self.music_until = 0.0
        self.origin = "local"
        self.direct_request = False
        self.last_ok = False
        self.catalog = None
        self.chat = Conversation(db)
        self.stop = lambda: None
        self.mute = lambda: None
        self.ai = None
        self.partial = None
        self.state = lambda state: None
        self.register(
            "time",
            r"(?:подскажи |скажи )?(?:пожалуйста )?(?:который (?:сейчас )?час|"
            r"сколько (?:сейчас )?времени|сейчас который час|время)",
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
            "усни|спи|засыпай|засни|поспи|иди спать|ложись спать",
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
        if value:
            self.dialogue.refs.clear()
            self.music_until = 0.0
        return "Спящий режим." if value else "Слушаю."

    def register(
        self, name, pattern, fn, example, level=1, remote=True, *, prepare=None
    ):
        if (
            name in self.skills
            or level not in (1, 2, 3)
            or prepare is not None
            and level == 1
        ):
            raise ValueError(name)
        self.skills[name] = Skill(
            name,
            re.compile(pattern),
            fn,
            level,
            remote and level == 1,
            example,
            prepare,
        )

    @property
    def reference(self):
        return self.dialogue.get(self.origin)

    @property
    def context(self):
        return self.reference.site

    @context.setter
    def context(self, site):
        self.dialogue.set(self.origin, site=site)

    def _request(self, text):
        raw = activate(text, True)
        # The owner may already have named a scenario «Давай ...» or «Можешь ...».
        scenario = self.skills.get("scenario")
        if scenario and scenario.pattern.fullmatch(clean(raw)):
            return raw
        # Only remove these markers at the beginning, never inside an argument.
        raw = re.sub(
            r"^(?:так|слушай|ну вот|будь добр[а]?|будь любез(?:ен|на))[, ]+"
            r"(?=(?:можешь|сможешь|давай|открой|запусти|зайди|скажи|подскажи|"
            r"поставь|установи|включи|закрой|не|пожалуйста)\b)",
            "",
            raw,
            flags=re.I,
        )
        return spoken_request(raw)

    def match(self, s):
        s = clean(self._request(s))
        # Explicit refusal also wins over a user-defined scenario trigger.
        if re.match(r"^(?:но )?не (?:откр|включ|закр|выключ|запус)", s):
            return None, None
        # The generic app launcher also matches "включи …". Named skills
        # registered later (in particular the consent-gated recorder) take priority.
        fallback = None, None
        for sk in tuple(self.skills.values()):
            if m := sk.pattern.fullmatch(s):
                if sk.name == "app":
                    fallback = sk, m
                    continue
                return sk, m
        return fallback

    def split_sequence(self, text, source):
        """Speech often lacks commas. Split only after a self-contained intent.

        Once a note, message, search, dictation or other open-ended payload
        starts, every remaining word is data, even across later separators.
        """
        if source == "model":
            return [text]
        text = self._request(text)
        if source == "voice":
            # Vosk sometimes joins «открой-ка» and «мне». Only disambiguate
            # navigation to an explicit site followed by a channel request.
            text = re.sub(
                r"^открыл ко мне (?=(?:яндекс|ютуб) зайти на канал )",
                "открой ",
                text,
                flags=re.I,
            )
        parts = []
        start = 0
        for boundary in BOUNDARY.finditer(text):
            implicit = boundary.lastgroup == "gap"
            if implicit and source != "voice":
                continue
            piece = text[start : boundary.start()]
            # At the start of a channel name, an imperative can be part of
            # the title. Only an explicit conjunction may split it here.
            if implicit and re.search(
                r" (?:канал|с канала|от канала|на канале)$", clean(piece)
            ):
                continue
            intent, _ = self.match(piece)
            if intent and intent.name.startswith(("place_", "browser_", "desk_")):
                intent_name = "app"
            else:
                intent_name = intent.name if intent else ""
            if implicit and intent_name not in CHAIN_VOICE:
                continue
            if intent_name not in CHAIN:
                break
            parts.append(piece)
            if len(parts) >= 10:
                return [*parts, text[boundary.end() :]]
            start = boundary.end()
        parts.append(text[start:])
        if source == "voice":
            return [voice_part(part) for part in parts]
        return parts

    def cancelled(self):
        """Recheck the origin of a running request before each new action."""
        if self.cancel.is_set():
            return True
        if self._permit is not None and not self._permit():
            self.cancel.set()
            return True
        return False

    def wait(self, seconds):
        """Cancellable scenario delay, including expiry or revocation of its caller."""
        if self._permit is None:
            return self.cancel.wait(seconds)
        end = time.monotonic() + seconds
        while not self.cancelled():
            remaining = end - time.monotonic()
            if remaining <= 0:
                return False
            self.cancel.wait(min(remaining, 0.1))
        return True

    def quick_reply(self, text, source):
        """Answer a read-only, exact local intent while a cancelled worker unwinds."""
        if (
            source in ("local", "voice")
            and not self.sleeping
            and len(text) <= 4096
            and not SECRET.search(text)
        ):
            skill, match = self.match(text)
            if (
                skill
                and skill.level == 1
                and skill.name in {"hello", "time", "date", "calc"}
            ):
                result = skill.fn(match)
                self.db.add("event", f"{source} · {skill.name} · готово")
                return result
        return "Ресурс ещё занят. Новый запрос не запускался. Доступны время, дата, приветствие и калькулятор."

    def run(self, s, source="local", depth=0, *, permit=None):
        if source not in ("local", "voice", "phone", "model"):
            return "Отказано."
        if not s.strip() or len(s) > 4096 or depth > 2:
            return "Уточните команду."
        if SECRET.search(s):
            return "Не обрабатываю возможные секреты."
        with self.lock:
            if depth:
                return self._run(s, source, depth)
            self.cancel.clear()
            self._permit = permit
            try:
                return self._run(s, source, depth)
            finally:
                self._permit = None

    def _run(self, s, source, depth):
        s = activate(s, True)
        if self.sleeping and clean(s) not in ("проснись", "пробудись"):
            return ""
        direct_voice = source == "voice" and not depth
        if direct_voice:
            seconds = self.db.get("dialog_seconds", 0)
            dialog = type(seconds) is int and 3 <= seconds <= 30
            pending, self.music_until = self.music_until, 0.0
            if dialog and self.dialogue.get(source).site == "youtube":
                request = clean(self._request(s))
                if request in ("найди там музыку", "поищи там музыку"):
                    self.music_until = time.monotonic() + seconds
                    self.last_ok = False
                    trace(self.db, "CLARIFY")
                    return "Какую именно?"
                if pending > time.monotonic() and re.fullmatch(
                    r"(?:что[- ]нибудь )?(?:спокойное|веселое|энергичное|тихое|для сна|для работы|для учебы)",
                    request,
                ):
                    s = "найди там музыку " + request

            # A spoken revision is one proposal. Never execute the first target.
            revision = re.fullmatch(
                r"(открой|запусти) ([а-яa-z]+)[, ]+(?:нет|точнее|то есть)[, ]+"
                r"(?:(?:открой|запусти) )?([а-яa-z]+)",
                clean(self._request(s)),
            )
            if revision:
                from .catalog import NAMES

                known = set(NAMES) | set(NAMES.values())
                if revision[2] not in known or revision[3] not in known:
                    self.last_ok = False
                    return "Уточните название программы."
                return self._corrected(s, revision[1] + " " + revision[3])
        parts = self.split_sequence(s, source)
        if direct_voice and len(parts) == 1:
            original, _ = self.match(parts[0])
            if original and original.name == "app":
                from .speech.corrections import resolve

                try:
                    target = resolve(self.db, parts[0])
                except ValueError:
                    self.last_ok = False
                    return "Проверьте словарь исправлений."
                if target:
                    return self._corrected(s, target)
        if len(parts) > 10:
            return "Слишком много действий."
        replies = []
        for index, part in enumerate(parts):
            if self.cancelled():
                if not replies or replies[-1] != "Отменено.":
                    replies.append("Отменено.")
                break
            replies.append(self.single(part, source, depth))
            if self.sleeping:
                break
            if not self.last_ok and index + 1 < len(parts):
                # Independent, self-contained requests may still complete. Never
                # continue a failed chain into navigation or a foreground action.
                rest = (self.match(x)[0] for x in parts[index + 1 :])
                if all(
                    sk and sk.name in {"time", "date", "status", "volume", "sound"}
                    for sk in rest
                ):
                    continue
                replies.append(
                    f"Остановлено на шаге {index + 1}. Остальные действия пропущены."
                )
                break
        return "\n".join(filter(None, replies))

    def _corrected(self, original, target):
        self.last_ok = False
        skill, _ = self.match(target)
        if (
            not skill
            or skill.name != "app"
            or len(self.split_sequence(target, "voice")) != 1
        ):
            return "Уточните название программы."
        if self.cancelled() or not self.confirm(
            2, f"Распознано • {original}\nВыполнить • {target}?"
        ):
            return "Отменено."
        if self.cancelled():
            return "Отменено."
        return self.single(target, "voice", 0)

    def single(self, s, source, depth):
        self.origin = source
        ref = self.reference
        if ref.selection is not None:
            s = ref.selection.followup(s)
        sk, m = self.match(s)
        name = sk.name if sk else "unknown"
        if name != "channel_pick":
            ref.selection = None
        self.direct_request = depth == 0
        if self.catalog and name != "apps_choose":
            self.catalog.pending = None
        status = "отказ"
        desktop_input = source in ("local", "voice") and not depth
        if desktop_input:
            trace(self.db, "VOICE" if source == "voice" else "KEYS")
            if sk:
                trace(
                    self.db,
                    {"time": "CLOCK", "app": "APP", "place_Taskmgr.exe": "TASKMGR"}.get(
                        name, "LOCAL"
                    ),
                )
        try:
            if not sk:
                if re.match(
                    r"^в (?:chrome|хроме|edge|firefox|проводнике|spotify|vlc|браузере) (?:открой|включи|закрой|запусти|нажми|сделай|переключи|покажи) ",
                    clean(spoken_request(s)),
                ):
                    return "Это действие в программе не поддерживается. Проверьте раздел «Голосовые команды»."
                if re.match(
                    r"^(?:но )?не (?:откр|включ|закр|выключ|запус|став|удал|переключ|перезагру|нажим|переход)",
                    clean(spoken_request(s)),
                ):
                    return "Действие не выполняю."
                if source == "voice":
                    status = "уточнение"
                    return "Уточните команду. Повторите фразу или выберите пример в «Голосовых командах». Для чата введите вопрос с клавиатуры."
                if source == "local" and not depth and self.ai:
                    name = "dialog"
                    trace(self.db, "CHAT")
                    self.state("Обработка")
                    result = self.ai(s)
                    trace(self.db, "AI_REPLY")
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
            browser_target = None
            detail = s
            if (
                name in ("keys", "window", "dictate", "named")
                and getattr(self.desktop, "needs_focus", False) is True
            ):
                from .control import target_window, focus

                if name == "keys" and ("вкладк" in m[0] or "страницу" in m[0]):
                    from .window_actions import select

                    browser_target = select(self, "browser")
                    target = (browser_target.hwnd, browser_target.title)
                else:
                    target = target_window(m[2] if name == "named" else "")
                detail += "\nОкно • " + target[1][:150]
                if name == "dictate":
                    detail += "\nТекст заменит содержимое буфера обмена."
            if name in (
                "timer",
                "send_mail",
                "channel",
                "video_by_date",
                "search",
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
            if sk.prepare is not None:
                detail, m = sk.prepare(m)
            if (sk.level > 1 or source == "model") and not self.confirm(
                sk.level, detail
            ):
                return "Отменено."
            if self.cancelled():
                status = "отменено"
                return "Отменено."
            if browser_target:
                from .window_actions import activate as activate_window

                activate_window(browser_target)
            elif target:
                focus(target)
            self.state("Выполнение")
            result = sk.fn(m) if name != "scenario" else sk.fn(m, source, depth)
            status = "готово"
            if name == "scenario":
                if self.cancel.is_set():
                    status = "отменено"
                elif "Не удалось" in result or "Недоступно" in result:
                    status = "частично"
                elif result == "Условие не выполнено.":
                    status = "пропущено"
            return result
        except Clarify as exc:
            status = "уточнение"
            return str(exc)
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
            self.last_ok = status == "готово"
            if desktop_input and name != "dialog":
                trace(
                    self.db,
                    {
                        "уточнение": "CLARIFY",
                        "готово": "DONE",
                        "отказ": "CANCEL",
                        "отменено": "CANCEL",
                    }.get(status, "LOCAL_FAIL"),
                )
            self.db.add("event", f"{source} · {name} · {status}")
