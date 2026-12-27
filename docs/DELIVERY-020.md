# AKI 0.2.0 · передача тестовой сборки Windows x64

[Ветка разработки](https://github.com/bypalach/aki/tree/feature/aki-voice-020) · [Исходники сборки](https://github.com/bypalach/aki/commit/4907e650521742ecd74fb2c2069f2e3433c7d3b2) · [Сборка №49](https://github.com/bypalach/aki/actions/runs/52116667548) · [История изменений](https://github.com/bypalach/aki/compare/c9cf4e6...feature/aki-voice-020)

## Установка

1. Скачайте [установщик и хеш](https://github.com/bypalach/aki/actions/runs/52116667548/artifacts/17979498851) или [полный архив с переносимой версией и исходниками сборки](https://github.com/bypalach/aki/actions/runs/52116667548/artifacts/17979339295). В GitHub может потребоваться вход. Срок хранения по данным Actions — до 03.01.2027 13:52 UTC. Это тестовая версия для личного использования, без подписи Authenticode. Публичного релиза 0.2.0 нет.
2. Извлеките архив. В PowerShell проверьте `Get-FileHash .\AKI-Setup.exe -Algorithm SHA256`. Сравните с контрольной суммой ниже. При расхождении не запускайте файл. Не отключайте защиту Windows.
3. Завершите приложение через трей. Отдельно сохраните старый установщик и резервные копии `%LOCALAPPDATA%\AKI` и внешнего каталога моделей. Запустите AKI-Setup.exe под прежней учётной записью Windows. Для чтения защищённых профилей нужен доступ к тому же DPAPI.
4. Сверьте голосовые профили, пороги, настройки и список установленных моделей. В «Моделях ИИ» установите недостающие компоненты. Базовый набор включает Vosk Small RU, WeSpeaker и Silero VAD. По желанию сравните GigaAM v4 и Whisper Small. Полные веса STT отдельно от установщика. Для старого профиля Vosk сохраните прежнюю модель диктора.

SHA-256 AKI-Setup.exe, 265 595 052 байта, версия файла и продукта 0.2.0.0

```text
b727ade7743071180130c92c2c3db24c48cefe2d6cf1939c7b9606db8e254f87
```

## Первая проверка без выполнения действий

- В разделе «Голос» выберите вход и нажмите «Проверить микрофон». Оставьте проверку владельца включённой. Для новой регистрации запишите три разные фразы. Не перезаписывайте старый профиль без необходимости.
- Остановите фон. Откройте [«Голосовой центр» → «Калибровка»](CALIBRATION-020.md). Сначала три секунды сохраняйте тишину, затем произнесите «Аки» десять раз. Можно сохранить только имя. Полная калибровка включает ещё 15 фраз настройки и 4 контрольных фразы. Сравните результат до применения рекомендации.
- Отключите «Окей» на время проверки. Для каждой строки [листа из 54 фраз](VOICE-CHECK-020.tsv) сначала нажимайте «Проверить имя». Результаты в тишине и с шумом запишите раздельно. По возможности используйте автономный HTML из передачи. В исходниках он создаётся командой `python -m handoff.voice_sheet020 AKI-0.2.0-check.html`.
- В диагностике сравните одну и ту же контрольную запись через установленные движки. Только после этого проверьте «Говорить» и «По имени в фоне» без интернета вопросом «Который час?». При отказе SHORT сравните с «Скажи сколько сейчас времени?». Не снижайте порог владельца для прохождения теста.
- [Приёмка, проверка устройств, режима игры и откат](VOICE-TESTING-020.md) · [Лицензии и веса](STT-020.md) · [Продолжение разработки](CONTINUE-020.md).

## Что изменилось

В 0.1.12 и исходной 0.1.13 чтение микрофона и распознавание шли последовательно, обращение в основном зависело от текста Vosk. В 0.2.0 приём блоков продолжается во время STT. Потоковый детектор использует локальные образцы имени. Vosk, GigaAM или Faster-Whisper могут обрабатывать предложения. Для подтверждения сомнительного восстановления требуется согласие на экране. Распознавание владельца, разрешения и подтверждения остаются отдельными проверками.

Исправлены потеря первых фонем и сброс состояния на границах блоков, доставка устаревших запросов при остановке и переподключении, подмешивание лишней тишины при проверке диктора, повторная загрузка GigaAM в диктовке, лишняя отрисовка в экономичном и игровом режимах. После неудачной сборки №48 исправлена компоновка узкого окна черновика. Изменения кода приложения закончены в 4907e65. Далее менялись только проверочные сценарии и документы.

## Сводка измерений

| Проверка | Результат |
|---|---|
| Windows Server 2025, Python 3.11 | 1366 пройдено, 12 пропущено. Проверены установка, переход с 0.1.12, откат и удаление |
| Linux, Python 3.12 | 1375 пройдено, 3 проверки Windows API пропущены |
| Текстовые примеры | 1126/1126 намерений и 936/936 аргументов. Для 0.1.12 и основы 0.1.13 — 972/1126 и 782/936 |
| Проверка имени на пяти голосах Silero, тишина и шум 20 дБ | GigaAM 78/100 и 74/100. Vosk 74/100 и 42/100 |
| Восемь часов синтетического фона на профиль | 0 и 1 ложный акустический кандидат. Цель строго менее одного не достигнута для второго профиля |
| Размеченная речь FLEURS, 24 фразы | WER GigaAM 3,07%, Whisper Small 13,04%, Vosk 17,65% |
| Окно с прогретыми Vosk и WeSpeaker, Linux, тишина | CPU одного ядра 38,92% → 4,20%, максимум RSS в выборке после изменения 425,4 МиБ |
| Короткий вопрос через кнопку, один замер на движок | GigaAM 823 мс, Whisper Small 4851 мс до подменённого обработчика |

Цели по имени, задержке и CPU в этих пробах не достигнуты. Результаты на синтетических голосах не дают оценку точности на ПК владельца. Не проверены чистая Windows 11, реальные WASAPI и Bluetooth, физическое эхо, игры, CUDA и большие варианты Whisper. Исходный файл диагностики недоступен, использована сводка. У NO_NAME нет эталонных фраз. [Аудит](VOICE-AUDIT-020.md) · [Архитектура](VOICE-ARCHITECTURE-020.md) · [Измерения с методикой](VOICE-BENCHMARK-020.md) · [Известные ограничения](KNOWN-ISSUES-020.md).

## Изменённые файлы

114 файлов относительно 0.1.13 (c9cf4e6), включая проверки, инструкции и этот отчёт.

| Файл | Статус |
|---|---|
| [`.github/workflows/windows.yml`](../.github/workflows/windows.yml) | Изменён |
| [`CHANGELOG.md`](../CHANGELOG.md) | Изменён |
| [`HANDOFF.md`](../HANDOFF.md) | Изменён |
| [`PROGRESS.md`](../PROGRESS.md) | Изменён |
| [`README.md`](../README.md) | Изменён |
| [`aki/__init__.py`](../aki/__init__.py) | Изменён |
| [`aki/catalog.py`](../aki/catalog.py) | Изменён |
| [`aki/core.py`](../aki/core.py) | Изменён |
| [`aki/diagnostics.py`](../aki/diagnostics.py) | Изменён |
| [`aki/hardware.py`](../aki/hardware.py) | Изменён |
| [`aki/mobile.py`](../aki/mobile.py) | Изменён |
| [`aki/model_ui.py`](../aki/model_ui.py) | Изменён |
| [`aki/profile.py`](../aki/profile.py) | Изменён |
| [`aki/speech/__init__.py`](../aki/speech/__init__.py) | Добавлен |
| [`aki/speech/backends.py`](../aki/speech/backends.py) | Добавлен |
| [`aki/speech/benchmark.py`](../aki/speech/benchmark.py) | Добавлен |
| [`aki/speech/calibration.py`](../aki/speech/calibration.py) | Добавлен |
| [`aki/speech/capture.py`](../aki/speech/capture.py) | Добавлен |
| [`aki/speech/corrections.py`](../aki/speech/corrections.py) | Добавлен |
| [`aki/speech/dictionary_ui.py`](../aki/speech/dictionary_ui.py) | Добавлен |
| [`aki/speech/endpoint.py`](../aki/speech/endpoint.py) | Добавлен |
| [`aki/speech/filters.py`](../aki/speech/filters.py) | Добавлен |
| [`aki/speech/lab.py`](../aki/speech/lab.py) | Добавлен |
| [`aki/speech/lab_ui.py`](../aki/speech/lab_ui.py) | Добавлен |
| [`aki/speech/performance.py`](../aki/speech/performance.py) | Добавлен |
| [`aki/speech/pipeline.py`](../aki/speech/pipeline.py) | Добавлен |
| [`aki/speech/recognition.py`](../aki/speech/recognition.py) | Добавлен |
| [`aki/speech/users_ui.py`](../aki/speech/users_ui.py) | Добавлен |
| [`aki/speech/wake.py`](../aki/speech/wake.py) | Добавлен |
| [`aki/speech/whisper_pack.py`](../aki/speech/whisper_pack.py) | Добавлен |
| [`aki/speech/whisper_ui.py`](../aki/speech/whisper_ui.py) | Добавлен |
| [`aki/transcript_ui.py`](../aki/transcript_ui.py) | Изменён |
| [`aki/ui.py`](../aki/ui.py) | Изменён |
| [`aki/voice.py`](../aki/voice.py) | Изменён |
| [`checks/audio_versions020.py`](../checks/audio_versions020.py) | Добавлен |
| [`checks/bench_stt020.py`](../checks/bench_stt020.py) | Добавлен |
| [`checks/filters020.py`](../checks/filters020.py) | Добавлен |
| [`checks/fleurs020.py`](../checks/fleurs020.py) | Добавлен |
| [`checks/followup_voices.py`](../checks/followup_voices.py) | Изменён |
| [`checks/idle020.py`](../checks/idle020.py) | Добавлен |
| [`checks/intent020.py`](../checks/intent020.py) | Добавлен |
| [`checks/pcm_input.py`](../checks/pcm_input.py) | Добавлен |
| [`checks/primary020.py`](../checks/primary020.py) | Добавлен |
| [`checks/reconnect020.py`](../checks/reconnect020.py) | Добавлен |
| [`checks/soak020.py`](../checks/soak020.py) | Добавлен |
| [`checks/speaker_frames020.py`](../checks/speaker_frames020.py) | Добавлен |
| [`checks/voice_report.py`](../checks/voice_report.py) | Изменён |
| [`checks/voice_routes.py`](../checks/voice_routes.py) | Изменён |
| [`checks/voice_sheet020.py`](../checks/voice_sheet020.py) | Добавлен |
| [`checks/voice_trials020.py`](../checks/voice_trials020.py) | Добавлен |
| [`checks/wake020.py`](../checks/wake020.py) | Добавлен |
| [`checks/wake_acceptance020.py`](../checks/wake_acceptance020.py) | Добавлен |
| [`checks/wake_gate020.py`](../checks/wake_gate020.py) | Добавлен |
| [`checks/windows_installer.py`](../checks/windows_installer.py) | Изменён |
| [`docs/CALIBRATION-020.md`](../docs/CALIBRATION-020.md) | Добавлен |
| [`docs/CONTINUE-020.md`](../docs/CONTINUE-020.md) | Добавлен |
| [`docs/DELIVERY-020.md`](../docs/DELIVERY-020.md) | Добавлен |
| [`docs/FILTERS-020.md`](../docs/FILTERS-020.md) | Добавлен |
| [`docs/FOLLOWUP-020.md`](../docs/FOLLOWUP-020.md) | Добавлен |
| [`docs/INTENT-020.md`](../docs/INTENT-020.md) | Добавлен |
| [`docs/KNOWN-ISSUES-020.md`](../docs/KNOWN-ISSUES-020.md) | Добавлен |
| [`docs/SETUP-RU.md`](../docs/SETUP-RU.md) | Изменён |
| [`docs/SOAK-020.md`](../docs/SOAK-020.md) | Добавлен |
| [`docs/SPEAKER-FRAMES-020.md`](../docs/SPEAKER-FRAMES-020.md) | Добавлен |
| [`docs/SPEECH.md`](../docs/SPEECH.md) | Изменён |
| [`docs/STT-020.md`](../docs/STT-020.md) | Добавлен |
| [`docs/USERS-020.md`](../docs/USERS-020.md) | Добавлен |
| [`docs/VOICE-ARCHITECTURE-020.md`](../docs/VOICE-ARCHITECTURE-020.md) | Добавлен |
| [`docs/VOICE-AUDIT-020.md`](../docs/VOICE-AUDIT-020.md) | Добавлен |
| [`docs/VOICE-BENCHMARK-020.md`](../docs/VOICE-BENCHMARK-020.md) | Добавлен |
| [`docs/VOICE-CHECK-020.tsv`](../docs/VOICE-CHECK-020.tsv) | Добавлен |
| [`docs/VOICE-TESTING-020.md`](../docs/VOICE-TESTING-020.md) | Добавлен |
| [`docs/WAKE-020.md`](../docs/WAKE-020.md) | Добавлен |
| [`docs/WAKE-GATE-020.md`](../docs/WAKE-GATE-020.md) | Добавлен |
| [`docs/WINDOWS.md`](../docs/WINDOWS.md) | Изменён |
| [`handoff/voice_sheet020.py`](../handoff/voice_sheet020.py) | Добавлен |
| [`installer/AKI.manifest`](../installer/AKI.manifest) | Изменён |
| [`installer/freeze.py`](../installer/freeze.py) | Изменён |
| [`installer/installer.iss`](../installer/installer.iss) | Изменён |
| [`installer/package.py`](../installer/package.py) | Изменён |
| [`installer/resources.py`](../installer/resources.py) | Изменён |
| [`installer/verify.py`](../installer/verify.py) | Изменён |
| [`main.py`](../main.py) | Изменён |
| [`pyproject.toml`](../pyproject.toml) | Изменён |
| [`requirements-win311.txt`](../requirements-win311.txt) | Изменён |
| [`tests/test_backends020.py`](../tests/test_backends020.py) | Добавлен |
| [`tests/test_calibration020.py`](../tests/test_calibration020.py) | Добавлен |
| [`tests/test_capture020.py`](../tests/test_capture020.py) | Добавлен |
| [`tests/test_capture_epoch.py`](../tests/test_capture_epoch.py) | Изменён |
| [`tests/test_command_speech.py`](../tests/test_command_speech.py) | Изменён |
| [`tests/test_dictation.py`](../tests/test_dictation.py) | Изменён |
| [`tests/test_dictionary020.py`](../tests/test_dictionary020.py) | Добавлен |
| [`tests/test_draft_pool020.py`](../tests/test_draft_pool020.py) | Добавлен |
| [`tests/test_endpoint020.py`](../tests/test_endpoint020.py) | Добавлен |
| [`tests/test_fallback020.py`](../tests/test_fallback020.py) | Добавлен |
| [`tests/test_filters020.py`](../tests/test_filters020.py) | Добавлен |
| [`tests/test_followup_timings020.py`](../tests/test_followup_timings020.py) | Добавлен |
| [`tests/test_integrity.py`](../tests/test_integrity.py) | Изменён |
| [`tests/test_intent020.py`](../tests/test_intent020.py) | Добавлен |
| [`tests/test_lab020.py`](../tests/test_lab020.py) | Добавлен |
| [`tests/test_motion.py`](../tests/test_motion.py) | Изменён |
| [`tests/test_package.py`](../tests/test_package.py) | Изменён |
| [`tests/test_performance020.py`](../tests/test_performance020.py) | Добавлен |
| [`tests/test_pipeline020.py`](../tests/test_pipeline020.py) | Добавлен |
| [`tests/test_soak020.py`](../tests/test_soak020.py) | Добавлен |
| [`tests/test_speaker_frames020.py`](../tests/test_speaker_frames020.py) | Добавлен |
| [`tests/test_speech_tools020.py`](../tests/test_speech_tools020.py) | Добавлен |
| [`tests/test_stream_expiry020.py`](../tests/test_stream_expiry020.py) | Добавлен |
| [`tests/test_users020.py`](../tests/test_users020.py) | Добавлен |
| [`tests/test_voice_routes.py`](../tests/test_voice_routes.py) | Изменён |
| [`tests/test_wake020.py`](../tests/test_wake020.py) | Добавлен |
| [`tests/test_wake_attack020.py`](../tests/test_wake_attack020.py) | Добавлен |
| [`tests/test_wake_gate020.py`](../tests/test_wake_gate020.py) | Добавлен |
| [`tests/test_whisper_ui020.py`](../tests/test_whisper_ui020.py) | Добавлен |
