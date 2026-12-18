# Инженерные заметки

## Структура проекта

| Файлы | Ответственность |
|---|---|
| main.py | Точка входа, блокировка второго экземпляра, самопроверка |
| aki/assistant.py, core.py | Сборка реестра, активация, сопоставление, проверка источника и подтверждения |
| storage.py, memory.py, conversation.py | SQLite с WAL, настройки, журнал, явная память и защищённый контекст |
| voice.py, profile.py, russian.py | Поток PCM, Silero VAD через Sherpa-ONNX, Vosk, проверка диктора, нормализация чисел и синтез |
| intelligence.py, vision.py, models.py, speech_pack.py | Ленивый llama.cpp, структурированные предложения, анализ изображений, каталог файлов и SHA-256 |
| basic.py, windows.py, media.py, control.py, files.py | Быстрые навыки, системные адаптеры, ограниченные операции с документами |
| documents.py | Чтение TXT, MD и CSV. Ограничение времени и памяти дочернего процесса для PDF и DOCX |
| mail.py | Адресная книга и настройки SMTP под защитой DPAPI, подготовка точного текста для подтверждения, отправка через TLS |
| productivity.py, planning.py | Задачи, напоминания, разбор времени словами, календарь и вычисления |
| web.py, hardware.py, windows_info.py | Запросы к указанным сервисам, диагностика и сведения об оборудовании |
| scenarios.py, hotkeys.py | Редактор, проверка JSON, исполнение и RegisterHotKey |
| ui.py, art.py, onboarding.py | Qt Widgets, рисование, анимация, мастер, трей и окно поверх остальных |
| mobile.py, phone.html | FastAPI, Uvicorn, TLS, сопряжение, мобильная страница без CDN |
| updates.py | GitHub Releases, проверка целостности, ручной выбор версии |
| installer/, .github/workflows/ | Иконка, PyInstaller, Inno Setup, ручной CI |

Манифест AKI.exe задаёт UTF-8 и запуск от обычного пользователя. В окружениях со старой кодовой страницей Vosk получает проверенный короткий путь. PyTorch читает файл синтеза из уже открытого и проверенного потока. Обработка модели, микрофона, синтеза, загрузок и запросов выполняется вне потока GUI. Сигналы Qt возвращают результаты в основной поток. Команды сериализуются под RLock. Сервер возвращает конфликт, если исполнитель занят. Результат внешнего источника остаётся текстом. Для хранения профиля используются Windows DPAPI и атомарная замена файла. Журнал хранит тип операции и исход.

## Добавление навыка

Создайте доверенный Python-модуль с функцией install. Установите его при создании движка через параметр plugins. Код модулей не загружается из пользовательских сценариев или из сети.

```python
# my_skill.py
def install(engine):
    engine.register(
        "weekday",
        r"какой день недели",
        lambda match: weekday_name(),
        "Какой день недели?",
        level=1,
        remote=False,
    )

def weekday_name():
    from datetime import date
    return ("понедельник", "вторник", "среда", "четверг",
            "пятница", "суббота", "воскресенье")[date.today().weekday()]
```

```python
from aki.assistant import create
from aki.storage import Store
import my_skill
engine = create(Store(), plugins=(my_skill,))
print(engine.run("Аки, какой день недели?"))
```

По умолчанию подтверждение без подключённого интерфейса отклоняется. Для реальных операций явно выберите уровень и возможность вызова с телефона. Регулярные выражения проверяются через fullmatch. Обработчик запуска по псевдониму проверяется последним. Для навыка уровня 2 или 3 можно задать функцию prepare. Она получает совпадение и возвращает пару из текста подтверждения и зафиксированного аргумента будущего действия. Без согласия в интерфейсе исполнитель не вызывается. Функция подготовки не должна вызывать сеть или менять состояние компьютера. При расширении разрешений сценариев изменяется отдельный список ALLOWED с обязательными тестами. Любой сторонний код в процессе имеет права текущего пользователя.

## Проверки и воспроизводимость

- Основная цель — Python 3.11 x64 для Windows. Зафиксированные версии в requirements-win311.txt соответствуют окружению сборки. Два специфических колеса с официальных серверов имеют SHA-256. Сборка CPU не требует CUDA. Для pytest с GUI используется QT_QPA_PLATFORM=offscreen.
- Тест браузера включается переменной AKI_BROWSER с полным путём к Chromium при наличии пакета playwright. Он использует временный TLS-сертификат с привязкой публичного ключа, доступ только через 127.0.0.1 и тестовую БД. Проверяется верстка 320, 360, 390, 430 px.
- `AKI.exe --self-test C:\Temp\result.txt` создаёт текстовый отчёт и снимок окна рядом с ним. Каталог должен существовать. Статус PASS и код выхода 0 означают успешную проверку. Для полного аудиотеста добавьте `--check-models "путь к каталогу моделей"`. Нужны модели Vosk, VAD и Silero TTS, сетевых загрузок тест не делает.
- Тестовая сборка в этой сессии выполнена Windows-версиями PyInstaller и ISCC через Wine, отдельно от PowerShell-сценария. Перед выпуском для повседневного использования повторите на чистой Windows 11. См. [порядок проверки Windows](WINDOWS.md).
- Для ручного обновления после проверки исходников версия меняется одновременно в aki/__init__.py, pyproject.toml, installer/installer.iss, installer/AKI.manifest и CHANGELOG.md. Рабочий процесс не публикует releases и не меняет содержимое репозитория.

## Проверки на реальном движке

После установки зависимостей и загрузки нужных моделей запускать из корня распакованных исходников. Эти проверки используют временные каталоги и безопасный исполнитель. Голосовой тест регистрирует синтетический голос в отдельном профиле и не записывает микрофон. Переменная PYTHONUTF8 позволяет сохранять русскоязычный вывод при перенаправлении в файл.

~~~powershell
$env:PYTHONUTF8 = "1"
$Py = ".\.venv\Scripts\python.exe"
$Models = "$env:LOCALAPPDATA\AKI\models"
& $Py -m checks.offline_pipeline
& $Py -m checks.voice_pipeline $Models --phone
& $Py -m checks.wake_pipeline $Models
& $Py -m checks.documents_pipeline --models $Models
& $Py -m checks.llm_pipeline $Models "Qwen3 1.7B"
& $Py -m checks.vision_pipeline $Models
& $Py -m checks.windows_launch .\dist\AKI\AKI.exe --capture .\launch.png
~~~

Проверка offline_pipeline отключает DNS и попытки исходящих подключений через аудит Python в отдельном запуске. В неё можно передать --archive с путём к AKI-voice-ru.zip и --llm с путём к папке Qwen3 1.7B. Эти параметры включат реальные модели. Аудит не заменяет физическое отключение сети. Для оценки имени wake_pipeline использует пять синтезированных голосов, 80 обращений и 110 контрольных фраз. Публикуемые числа разделяют срабатывание имени, допуск по профилю и уверенности, а также совпадение одиночного намерения. Команды не исполняются. В documents_pipeline без аргументов проверяется извлечение текста из PDF инструкции, параметр --models дополнительно включает сводку.

Для 4B и 8B замените в строке проверки LLM название модели, например на «Qwen3 4B». Визуальная проверка обрабатывает копию docs/home.png и печатает короткое описание, корректность которого нужно оценить отдельно. Для проверки запуска нужен собранный EXE и интерактивный рабочий стол. Тест дважды открывает собственное окно на временной папке данных, закрывает его и проверяет содержимое базы и освобождение блокировки.

Для самостоятельной сборки дополнительного архива речи нужны установленные четыре голосовые модели. Запустите команду ниже из корня проекта. Скрипт сверяет SHA-256 каждого веса до архивации, проверяет ZIP, устанавливает его во временный каталог и сверяет распакованные файлы. В основной установщик архив не входит.

~~~powershell
& $Py installer/voice_pack.py $Models
~~~

Дополнительные ключи EXE для полной самопроверки можно комбинировать. Сценарий ниже требует четыре голосовые модели и Qwen3 1.7B. Без них оставьте только --self-test и --check-panel. Панель работает на временном порту 127.0.0.1. Проверяются TLS, сопряжение и вычисление. В этих тестах не отключается проверка сертификата.

~~~powershell
$Report = Join-Path $env:TEMP "aki-test.txt"
$ArgsForAKI = '--self-test "{0}" --check-panel --check-models "{1}" --check-llm "{1}" --check-document "{2}"' -f $Report, $Models, (Resolve-Path .\docs\AKI-guide-ru.pdf)
$Run = Start-Process .\dist\AKI\AKI.exe -ArgumentList $ArgsForAKI -PassThru -Wait
Get-Content $Report -Encoding UTF8
if ($Run.ExitCode -ne 0) { throw "AKI self-test failed" }
~~~

## Реализации и лицензии моделей

Исходные URL, точные размеры, версии и хеши перечислены в aki/models.py. Перед открытием pickle Silero проверяется закреплённый SHA-256. Сторонний PyTorch-пакет может выполнять код. Не заменяйте контрольные суммы без проверки происхождения.

| Источник | Назначение и условия |
|---|---|
| [Vosk](https://alphacephei.com/vosk/models), [пример диктора](https://github.com/alphacep/vosk-api/blob/master/python/example/test_speaker.py) | small-ru-0.22 и spk-0.4 под Apache-2.0. Один речевой декодер выдаёт слова с уверенностью и x-вектор. Короткие реплики менее надёжны |
| [Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx), [Silero VAD](https://github.com/snakers4/silero-vad) | Запуск ONNX VAD на CPU с частотой 16 кГц, веса MIT |
| [Silero Models](https://github.com/snakers4/silero-models) | v4_ru, русский, 24 кГц. В описании указана CC BY-NC, [полный текст лицензии](https://github.com/snakers4/silero-models/blob/master/LICENSE) содержит условие ShareAlike. Учтена CC BY-NC-SA 4.0. Только некоммерческое применение |
| [Qwen3 1.7B](https://huggingface.co/Qwen/Qwen3-1.7B-GGUF), [4B](https://huggingface.co/Qwen/Qwen3-4B-GGUF), [8B](https://huggingface.co/Qwen/Qwen3-8B-GGUF) | Мультиязычные GGUF под Apache-2.0. На всех трёх размерах проверены русский запрос на перевод и разбор действия. Возможны фактические ошибки |
| [Qwen2.5-VL](https://huggingface.co/ggml-org/Qwen2.5-VL-7B-Instruct-GGUF) | Экспериментальный визуальный анализ, Apache-2.0 по карточке модели |
| [llama.cpp](https://github.com/ggml-org/llama.cpp), [llama-cpp-python](https://github.com/abetlen/llama-cpp-python) | Локальный вывод через Python-интерфейс. Без сервера чата и внешних ключей |

Для извлечения текста PDF используется [pypdf](https://github.com/py-pdf/pypdf) 7.4.1 с лицензией BSD-3-Clause. DOCX разбирается напрямую через defusedxml без запуска Office. Для почты используется [SMTP_SSL из стандартной библиотеки Python](https://docs.python.org/3.11/library/smtplib.html) с обязательной проверкой сертификата.

Для проверки API использовались Context7, код официальных репозиториев GitHub и непосредственно установленные пакеты. Полезные ссылки — [Qt for Python](https://doc.qt.io/qtforpython-6/), [pycaw](https://github.com/AndreMiras/pycaw), [FastAPI](https://fastapi.tiangolo.com/), [PyInstaller](https://pyinstaller.org/), [Inno Setup](https://github.com/jrsoftware/issrc), [GitHub Releases](https://docs.github.com/en/rest/releases/releases). Официальные API данных — [Open-Meteo](https://open-meteo.com/), [MediaWiki](https://www.mediawiki.org/wiki/API:Main_page), [Home Assistant](https://developers.home-assistant.io/docs/api/rest/).

## Проверки версии 0.1.1

Для проверки установки весов без доступа к сети используйте исходный GGUF Qwen3 1.7B Q8_0 и AKI-voice-ru.zip. Пример для диска D с временным каталогом D:\Test и файлами в D:\AKI. В этом каталоге нужно от 2,5 ГБ свободного пространства помимо исходных файлов. Временные базы и установленные тестовые копии удаляются после выхода. Для запуска без проверки импорта подходят обычные параметры --check-models и --check-llm.

~~~powershell
$Py = ".\.venv\Scripts\python.exe"
$VoiceFile = 'D:\AKI\AKI-voice-ru.zip'
$ModelFile = 'D:\AKI\Qwen3-1.7B-Q8_0.gguf'
$Work = 'D:\Test'
& $Py -m checks.offline_pipeline --temp-dir $Work --archive $VoiceFile --import-gguf $ModelFile
$Report = Join-Path $Work 'AKI-check.txt'
$Options = '--self-test "{0}" --check-dir "{1}" --check-panel --check-voice-pack "{2}" --check-gguf "{3}"' -f $Report, $Work, $VoiceFile, $ModelFile
$Test = Start-Process .\dist\AKI\AKI.exe -ArgumentList $Options -PassThru -Wait
Get-Content -LiteralPath $Report -Encoding UTF8
if ($Test.ExitCode -ne 0) { throw "AKI self-test failed" }
~~~

Ключ --check-gguf предназначен для Qwen3 1.7B. В окне приложения разрешены все пять GGUF из каталога. Сначала копируется файл с подсчётом SHA-256. Неизвестные размеры и суммы отклоняются. Рабочая модель остаётся на месте до завершения проверки. Если в целевой папке обнаружен повреждённый файл, он переносится в резерв с суффиксом damaged. Чтение самой модели в память происходит при первом запросе к ИИ.

Для проверки звукового тракта на Linux с PortAudio и ALSA используйте отдельный процесс Python и команду ниже. Тест генерирует временную конфигурацию ALSA, подключает к двум именованным программным устройствам только синтетическую речь и проверяет амплитуду, спектр и распознавание. Аппаратный микрофон и динамики не используются.

~~~bash
python -m checks.portaudio_loop /путь/к/моделям
~~~

Проверка checks.windows_installer выполняет настоящую установку под текущей учётной записью, переустановку и удаление. Она предназначена только для одноразовой тестовой машины. При обнаружении прежней установки, ярлыков или автозапуска проверка останавливается. В ручном workflow её запускает одноразовый Windows runner после успешной сборки. Артефакт сохраняется только после проверки. Фактический запуск этого workflow на GitHub не производился.

Версия в свойствах EXE формируется installer/resources.py из pyproject.toml. Скрипт installer/verify.py сверяет номер сборки, манифест, файлы описаний WinRT, телефонную страницу и скомпилированный код модулей. Адаптер aki/media.py использует [PyWinRT](https://github.com/pywinrt/pywinrt) с лицензией MIT и [Windows.Media.Control](https://learn.microsoft.com/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager). Проверка импорта не отправляет команд в медиаплеер. Для реальной проверки нужен активный совместимый плеер в Windows.

В среде Wine без системной кодировки UTF-8 короткое имя может не создаваться для каталога с кириллицей, если тот вложен в другую точку монтирования. В таком случае исходная версия Python прекращает загрузку Vosk и предлагает выбрать папку с латинскими буквами. Когда том доступен как отдельный диск и Windows сообщает проверяемое короткое имя, тот же код работает. В AKI.exe манифест задаёт UTF-8.
