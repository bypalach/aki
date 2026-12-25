"""Support reports contain a fixed vocabulary, never command or exception text."""

import platform
import sqlite3
from collections import Counter
from datetime import datetime

from . import __version__

# Only keys are persisted. Do not add raw driver messages, arguments, model
# output, device names, matching scores, spoken text or file paths here.
STEPS = {
    "GUEST": "Разрешённый пользователь · только время и дата",
    "WAKE_CANDIDATE": "Слышу похожее на «Аки» · проверяю обращение",
    "STT_FALLBACK": "Основной движок не дал результата · пробую резервный движок",
    "DIALOG": "Слушаю продолжение разговора",
    "ACOUSTIC": "Подтвердите команду после акустического обращения",
    "START": "Запущена AKI",
    "STOP": "Действие остановлено",
    "KEYS": "Ввод с клавиатуры",
    "VOICE": "Голосовая команда",
    "CLOCK": "Локальная команда времени",
    "APP": "Локальный запуск приложения",
    "TASKMGR": "Локальный запуск Диспетчера задач",
    "LOCAL": "Обработчик локального реестра",
    "DONE": "Локальная команда выполнена",
    "LOCAL_FAIL": "Ошибка локального исполнителя",
    "CANCEL": "Операция отменена или отклонена",
    "CLARIFY": "Нужно уточнение. В чат не отправлено",
    "BUSY": "Выполняется предыдущий запрос",
    "ANY": "Принимаются команды от любого голоса. Подтверждения на ПК сохранены",
    "OWNER": "Включена проверка владельца",
    "MIC_OFF": "Микрофон выключен. Нажмите «Говорить» или «По имени в фоне»",
    "ONCE": "Говорить · одна команда",
    "CONTINUOUS": "По имени · ожидание обращения",
    "PROBE": "Проверка голоса без выполнения команды",
    "WAKE_TEST": "Проверка имени без сравнения голоса и выполнения команды",
    "WAKE_FOUND": "При проверке распознано имя «Аки»",
    "WAKE_ALIAS": "При проверке сработала настройка «Окей»",
    "WAKE_MISS": "При проверке обращение не распознано",
    "WAKE_UNCLEAR": "При проверке найдено имя, но фраза распознана неуверенно",
    "WAKE_EMPTY": "При проверке не распознано ни одного слова",
    "INPUT_OK": "Уровень входа в норме",
    "INPUT_NOISE": "В речевом фрагменте заметен постоянный шум",
    "INPUT_WEAK": "В речевом фрагменте слабый сигнал",
    "INPUT_CLIPPED": "В речевом фрагменте микрофон перегружен",
    "INPUT_GAP": "Потеряны аудиокадры. Незавершённая фраза сброшена",
    "LEVEL": "Проверка микрофона",
    "ENROLL": "Регистрация голоса",
    "DENIED": "Windows запретила доступ к микрофону",
    "MISSING": "Микрофон не подключён",
    "CHANGED": "Выбранный вход изменился. Выберите его заново",
    "UNAVAILABLE": "Не удалось открыть микрофон. Проверьте занятость устройства",
    "MODEL_REMOVED": "Удалена локальная копия модели",
    "MODEL_REMOVE_FAIL": "Не удалось удалить модель. Проверьте занятость и права на её папку.",
    "PACK": "Не хватает компонентов распознавания. Проверьте «Модели ИИ»",
    "INPUT_END": "Захват завершён",
    "INPUT": "Вход открыт. Жду звук",
    "SILENCE": "Нет сигнала. Проверьте выбранный вход и кнопку отключения",
    "SIGNAL": "Сигнал поступает",
    "NO_SPEECH": "Сигнал есть, речь не выделена. Подойдите ближе к микрофону",
    "ASR": "Речь выделена. Распознавание",
    "ASR_TIMEOUT": "Распознавание после имени заняло слишком много времени. Команда отменена",
    "ASR_EMPTY": "Слова не распознаны. Произнесите фразу разборчиво",
    "ASR_FAIL": "Ошибка распознавания. Проверьте голосовые модели",
    "GIGA_CHECK": "Повторное распознавание команды через GigaAM v4",
    "GIGA_FAIL": "GigaAM v4 недоступна. Проверьте модель. Использую Vosk",
    "GIGA_PROPOSAL": "Проверьте предложенную команду на ПК",
    "GIGA_MATCH": "Команда уточнена двумя распознавателями",
    "NAME": "Имя распознано",
    "NO_NAME": "Фрагмент без распознанного имени. Команда не запущена",
    "WAIT": "Имя распознано. Жду одну команду в течение 6 секунд",
    "EXPIRED": "Ожидание завершено. Повторите имя и команду",
    "PROFILE": "Профиль недоступен. Проверьте учётную запись Windows и регистрацию",
    "SHORT": "Мало речи для сравнения. Скажите «Скажи сколько сейчас времени»",
    "MISMATCH": "Голос не совпал. Повторите в тишине",
    "UNCLEAR": "Речь распознана неуверенно. Повторите команду",
    "VERIFIED": "Проверка владельца пройдена",
    "SLEEP": "Спящий режим. Скажите «Аки, проснись»",
    "DUPLICATE": "Повтор команды пропущен",
    "CHAT": "Текстовый запрос направлен в чат",
    "Q17": "Выбрана Qwen3 1.7B",
    "Q4": "Выбрана Qwen3 4B",
    "Q8": "Выбрана Qwen3 8B",
    "AI_OFF": "Диалоговая модель не выбрана",
    "AI_MISSING": "Нет выбранного GGUF",
    "AI_SIZE": "Неполный файл GGUF",
    "AI_READ": "Нет доступа к файлу GGUF",
    "AI_HASH": "SHA-256 GGUF не совпадает",
    "AI_FORMAT": "Формат GGUF или архитектура модели не поддерживаются",
    "AI_RAM": "Недостаточно памяти",
    "AI_START": "Запуск отдельного процесса llama.cpp",
    "AI_SPAWN": "Не удалось запустить процесс llama.cpp",
    "AI_STDIO": "Стандартные потоки процесса недоступны",
    "AI_REPAIRED": "Восстановлены стандартные потоки процесса",
    "AI_CHECK": "Процесс запущен. Проверка SHA-256 GGUF",
    "AI_CHECKED": "Файл проверен. Загрузка библиотеки llama.cpp",
    "AI_IMPORT": "Не загружена библиотека llama.cpp",
    "AI_CPU": "Процессор не поддерживает инструкцию движка",
    "AI_MODEL": "Библиотека готова. Загрузка модели",
    "AI_LOAD": "Движок не смог открыть проверенную модель",
    "AI_CONTEXT": "Ошибка контекста модели",
    "AI_READY": "Модель загружена",
    "AI_GENERATE": "Генерация ответа",
    "AI_REPLY": "Чат вернул ответ",
    "AI_FAILED": "Ошибка генерации ответа",
    "AI_TIMEOUT": "Время ожидания истекло",
    "AI_EXIT": "Процесс llama.cpp неожиданно завершился",
    "TTS": "Синтез речи",
    "TTS_PLAY": "Воспроизведение ответа",
    "TTS_FAIL": "Ошибка озвучивания",
}


def trace(db, code):
    if code not in STEPS:
        return
    try:
        db.add("diagnostic", code)
    except sqlite3.Error:
        # Running a command must not depend on free space for diagnostics.
        pass


def line(code):
    return f"[{code}] {STEPS[code]}"


def _entries(db):
    for _, code, _, stamp in db.rows("diagnostic"):
        if code in STEPS:
            try:
                stamp = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError):
                continue
            yield stamp, code


def lines(db):
    for stamp, code in _entries(db):
        yield f"{stamp}  {line(code)}"


# Export only known booleans. The snapshot describes the time of export,
# which may differ from the settings in use when a command failed.
_FLAGS = (
    ("hard_mute", False, "Запрет автозахвата"),
    ("listen_start", False, "Фоновое прослушивание при запуске"),
    ("free", False, "Обращение без имени"),
    ("okay", False, "Принимать «окей» за имя"),
    ("verify", True, "Проверка владельца"),
    ("command_giga", False, "GigaAM для команд"),
    ("voice_log", False, "Журнал текста обращений"),
)


def _settings(db):
    for key, default, label in _FLAGS:
        try:
            value = db.get(key, default)
        except (ValueError, TypeError, RecursionError):
            value = None
        state = "да" if value is True else "нет" if value is False else "неизвестно"
        yield f"{label} · {state}"


def _components(db):
    from .models import GIGA, local_directory, valid

    # model_root() logs an event on an inaccessible directory. Export is
    # read-only and must not substitute the default location in that case.
    try:
        selected = db.get("model_directory", "")
        root = db.root / "models"
        if selected != "":
            if not isinstance(selected, str):
                raise ValueError
            root = local_directory(selected)
            if root.name != "AKI-models" or not root.is_dir():
                raise ValueError
    except (OSError, ValueError, TypeError, RuntimeError):
        return "Речевые модели · проверьте выбранную папку"
    names = ("Речь RU", "Silero VAD", "Диктор", "Диктор Vosk", GIGA)
    from .speech import whisper_pack

    present = [name for name in names if valid(root, name)]
    present.extend(
        "Whisper " + key for key in whisper_pack.FILES if whisper_pack.valid(root, key)
    )
    return "Найдены по размеру файлов · " + (
        ", ".join(present) or "нет речевых моделей"
    )


_TIPS = {
    "DENIED": "В Windows разрешите доступ к микрофону для классических приложений.",
    "MISSING": "Подключите микрофон и обновите список устройств в «Голосе».",
    "CHANGED": "Выберите микрофон заново и проверьте уровень входа.",
    "UNAVAILABLE": "Закройте программы с монопольным доступом к микрофону.",
    "PACK": "В «Моделях ИИ» проверьте голосовой набор.",
    "SILENCE": "Проверьте аппаратную кнопку отключения и уровень входа.",
    "NO_SPEECH": "Повторите команду ближе к микрофону.",
    "ASR_TIMEOUT": "Закройте ресурсоёмкие программы и повторите через «Говорить».",
    "ASR_EMPTY": "Повторите через «Говорить» в тихом помещении.",
    "ASR_FAIL": "В «Моделях ИИ» проверьте распознавание и Silero VAD.",
    "NO_NAME": "В разделе «Голос» нажмите «Проверить имя». Для команды без имени используйте «Говорить».",
    "WAKE_MISS": "Проверьте выбранный вход. Скажите «Аки, который час?» в тишине.",
    "WAKE_UNCLEAR": "Повторите проверку медленнее, ближе к микрофону.",
    "WAKE_EMPTY": "Проверьте уровень входа. Скажите «Аки, который час?» без музыки.",
    "INPUT_GAP": "Закройте ресурсоёмкие программы и повторите через «Говорить».",
    "INPUT_NOISE": "Уменьшите фоновый шум, подойдите ближе к микрофону и проверьте имя.",
    "INPUT_CLIPPED": "Уменьшите усиление микрофона и проверьте имя.",
    "INPUT_WEAK": "Подойдите ближе к микрофону или увеличьте уровень входа.",
    "GIGA_FAIL": "Проверьте GigaAM v4 в «Моделях ИИ». До восстановления доступен Vosk.",
    "EXPIRED": "После имени произнесите команду в течение шести секунд.",
    "PROFILE": "Проверьте учётную запись Windows и доступ к профилю в «Голосе».",
    "SHORT": "Произнесите более длинную команду одной фразой.",
    "MISMATCH": "Проверьте вход и нажмите «Проверить голос» в тишине.",
    "UNCLEAR": "Повторите команду без фоновой музыки.",
    "CLARIFY": "Проверьте формулировку в разделе «Голосовые команды».",
    "LOCAL_FAIL": "Повторите команду с клавиатуры и проверьте сообщение исполнителя.",
}


def _voice_tip(history):
    """Local and keyboard requests share end codes. Only consider voice attempts."""
    voice = background = followup = False
    problem = None
    for stamp, code in history:
        if code in (
            "START",
            "CONTINUOUS",
            "ONCE",
            "INPUT_END",
            "MIC_OFF",
            "WAKE_TEST",
            "PROBE",
        ):
            background = code == "CONTINUOUS"
            followup = False
        elif code == "WAIT":
            followup = True
        elif code in (
            "NAME",
            "ANY",
            "VERIFIED",
            "EXPIRED",
            "ASR_TIMEOUT",
            "MISMATCH",
            "SHORT",
            "UNCLEAR",
        ):
            followup = False
        if background and code in ("NO_NAME", "ASR_EMPTY"):
            # Room speech is not evidence of a failed request. Do not obscure
            # the last actionable issue with an unrelated background segment.
            if not followup:
                continue
            followup = False
        if code == "START":
            voice, problem = False, None
        elif code in ("VOICE", "KEYS"):
            voice = code == "VOICE"
        elif code in ("DONE", "LOCAL_FAIL", "CLARIFY", "CANCEL"):
            if voice and code != "CANCEL":
                if code != "DONE":
                    problem = (stamp, code)
                elif not problem or problem[1] != "GIGA_FAIL":
                    problem = None
            voice = False
        elif code in _TIPS:
            problem = (stamp, code)
        elif problem and (
            (code == "SIGNAL" and problem[1] == "SILENCE")
            or (
                code in ("WAKE_FOUND", "WAKE_ALIAS")
                and problem[1]
                in ("WAKE_MISS", "WAKE_UNCLEAR", "WAKE_EMPTY", "NO_NAME", "ASR_EMPTY")
            )
            or (
                code == "INPUT_OK"
                and problem[1] in ("INPUT_WEAK", "INPUT_NOISE", "INPUT_CLIPPED")
            )
            or (code in ("GIGA_MATCH", "GIGA_PROPOSAL") and problem[1] == "GIGA_FAIL")
        ):
            problem = None
    if problem:
        stamp, code = problem
        yield f"Последнее затруднение с голосом · {stamp} · {code}"
        yield _TIPS[code]


def _speech_summary(history):
    """Count fixed codes in exactly the exported window, including earlier sessions."""
    counts = Counter(code for _, code in history)
    if not counts["ASR"] and not counts["VOICE"]:
        return
    yield f"Речь за показанные {len(history)} шагов"
    yield (
        f"Начатые распознавания · {counts['ASR']}   "
        f"Без имени · {counts['NO_NAME']}   Без слов · {counts['ASR_EMPTY']}"
    )
    yield (
        f"Имя с командой · {counts['NAME']}   Ожидание после имени · {counts['WAIT']}   "
        f"Передано голосом · {counts['VOICE']}"
    )
    active = False
    results = Counter()
    for _, code in history:
        if code in ("START", "KEYS", "VOICE"):
            active = code == "VOICE"
        elif active and code in ("DONE", "CLARIFY", "LOCAL_FAIL", "CANCEL"):
            results[code] += 1
            active = False
    yield (
        f"Выполнено · {results['DONE']}   Уточнение · {results['CLARIFY']}   "
        f"Ошибка выполнения · {results['LOCAL_FAIL']}   Отменено · {results['CANCEL']}"
    )
    if counts["NO_NAME"] or counts["ASR_EMPTY"]:
        yield "Возможна фоновая речь. Число фрагментов не равно числу обращений."
        yield "Для точной проверки остановите фон и нажмите «Голос → Проверить имя»."
    yield ""


def report(db):
    system = platform.system()
    os_name = system if system in ("Windows", "Linux", "Darwin") else "Другая ОС"
    heading = f"AKI {__version__} · {os_name} · местное время"
    history = list(reversed(list(_entries(db))))
    return "\n".join(
        [
            heading,
            "На момент экспорта",
            *_settings(db),
            _components(db),
            "",
            *_speech_summary(history),
            *_voice_tip(history),
            "Ход обработки",
            *(f"{stamp}  {line(code)}" for stamp, code in history),
            "",
        ]
    )
