"""Support reports contain a fixed vocabulary, never command or exception text."""

import platform
import sqlite3
from datetime import datetime

from . import __version__

# Only keys are persisted. Do not add raw driver messages, arguments, model
# output, device names, matching scores, spoken text or file paths here.
STEPS = {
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
    "LEVEL": "Проверка микрофона",
    "ENROLL": "Регистрация голоса",
    "DENIED": "Windows запретила доступ к микрофону",
    "MISSING": "Микрофон не подключён",
    "CHANGED": "Выбранный вход изменился. Выберите его заново",
    "UNAVAILABLE": "Не удалось открыть микрофон. Проверьте занятость устройства",
    "PACK": "Не хватает компонентов распознавания. Проверьте «Модели ИИ»",
    "INPUT_END": "Захват завершён",
    "INPUT": "Вход открыт. Жду звук",
    "SILENCE": "Нет сигнала. Проверьте выбранный вход и кнопку отключения",
    "SIGNAL": "Сигнал поступает",
    "NO_SPEECH": "Сигнал есть, речь не выделена. Подойдите ближе к микрофону",
    "ASR": "Речь выделена. Распознавание",
    "ASR_EMPTY": "Слова не распознаны. Произнесите фразу разборчиво",
    "ASR_FAIL": "Ошибка распознавания. Проверьте голосовые модели",
    "NAME": "Имя распознано",
    "NO_NAME": "Имя не распознано. Скажите «Аки, который час?» одной фразой",
    "WAIT": "Имя распознано. Жду одну команду в течение 6 секунд",
    "EXPIRED": "Время ожидания истекло. Повторите имя и команду",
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


def lines(db):
    for _, code, _, stamp in db.rows("diagnostic"):
        if code in STEPS:
            try:
                stamp = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError):
                continue
            yield f"{stamp}  {line(code)}"


def report(db):
    system = platform.system()
    os_name = system if system in ("Windows", "Linux", "Darwin") else "Другая ОС"
    heading = f"AKI {__version__} · {os_name} · местное время"
    return "\n".join([heading, *reversed(list(lines(db))), ""])
