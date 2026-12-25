"""Guided RAM-only voice setup and independent WAV inspection."""

from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import calibration as cal
from . import lab, wake
from .recognition import voiced_frames


class LabDialog(QDialog):
    def __init__(self, w):
        from ..ui import button, label, row

        super().__init__(w)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("AKI · Голосовой центр")
        self.resize(720, 570)
        self.w = w
        self.voice = w.voice
        self.db = w.db
        self.cancel = Event()
        self.busy = False
        self.clips = []
        self.names = []
        self.x = None
        self.plan = {}
        self.enrollment = []
        layout = QVBoxLayout(self)
        self.tabs = tabs = QTabWidget()
        layout.addWidget(tabs)
        self.options = {}
        for title in ("Основные", "Дополнительно"):
            page = QWidget()
            tabs.addTab(page, title)
            form = QFormLayout(page)
            if title == "Основные":
                self.option(
                    form,
                    "Основной движок",
                    "stt_primary",
                    "auto",
                    ["auto", "vosk", "giga", "small", "medium", "large-v3-turbo"],
                )
                self.option(
                    form,
                    "Резервный движок",
                    "stt_backup",
                    "auto",
                    ["auto", "vosk", "giga", "small", "medium", "large-v3-turbo"],
                )
                self.option(
                    form, "Чувствительность имени", "wake_sensitivity", 50, (0, 100)
                )
                self.option(
                    form,
                    "Продолжение диалога, с",
                    "dialog_seconds",
                    0,
                    [0, *range(3, 31)],
                )
                form.addRow(
                    label(
                        "0 отключает продолжение. Для диалога включите проверку владельца и фоновое прослушивание. Режим производительности выбирается в настройках системы.",
                        "muted",
                        True,
                    )
                )
                form.addRow(
                    label(
                        "Установлены • "
                        + (", ".join(self.voice.pool.available()) or "нет движков"),
                        "muted",
                        True,
                    )
                )
                form.addRow(button("Удалить образцы имени", self.forget, "chip"))
            else:
                self.option(
                    form,
                    "Повторное обращение, мс",
                    "wake_cooldown_ms",
                    1200,
                    (300, 5000),
                )
                self.option(form, "Кольцевой буфер, с", "ring_seconds", 2, (1, 5))
                self.option(form, "Минимум речи, мс", "min_voice_ms", 160, (100, 350))
                self.option(form, "Адаптивная пауза", "adaptive_pause", True, None)
                self.option(
                    form,
                    "Whisper · устройство",
                    "stt_device",
                    "cpu",
                    ["cpu", "auto", "cuda"],
                )
                self.option(form, "Whisper · потоки", "stt_threads", 2, (1, 8))
                self.option(form, "Whisper · ширина поиска", "stt_beam", 1, (1, 5))
                self.option(form, "Ослаблять гул ниже 70 Гц", "highpass", False, None)
                self.option(form, "Ослабить тихий фон", "noise_gate", False, None)
                self.option(
                    form,
                    "Вычитать эхо Silero (опытный режим)",
                    "echo_filter",
                    False,
                    None,
                )
            form.addRow(button("Применить настройки", self.apply, "chip"))
        test = QWidget()
        tabs.addTab(test, "Диагностика")
        form = QVBoxLayout(test)
        form.addWidget(
            label(
                "Без выполнения команд. Запись включается только кнопкой. WAV сохраняется отдельно по вашему запросу.",
                "muted",
                True,
            )
        )
        form.addWidget(
            row(
                button("Записать 6 с", lambda: self.take(6, self.inspect), "chip"),
                button("Открыть WAV", self.open_file, "chip"),
                button("Сохранить WAV", self.save_file, "chip"),
            )
        )
        form.addWidget(button("Сравнить движки на этой записи", self.compare, "chip"))
        form.addStretch()
        wizard = QWidget()
        tabs.addTab(wizard, "Калибровка")
        form = QVBoxLayout(wizard)
        form.addWidget(
            label(
                "Проверьте выбранный вход в разделе «Голос». Дождитесь надписи «Идёт запись». Отдельно скажите имя 10 раз, затем прочитайте 15 фраз и 4 контрольные. До сохранения все образцы остаются в памяти.",
                "muted",
                True,
            )
        )
        self.prompt = label("", "tag", True)
        form.addWidget(self.prompt)
        self.next_button = button("Записать", self.next_step, "chip")
        form.addWidget(self.next_button)
        self.save_names = button("Сохранить только имя", self.save_name, "chip")
        self.save_names.setEnabled(False)
        form.addWidget(self.save_names)
        self.use = button("Применить рекомендацию", self.adopt, "chip")
        self.use.setEnabled(False)
        form.addWidget(self.use)
        form.addStretch()
        self.noise = None
        self.prompt_next()
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(130)
        layout.addWidget(self.output)
        self.quit_button = button("Закрыть", self.reject, "chip")
        layout.addWidget(self.quit_button)
        self.report(self.stats())

    def stats(self):
        s = self.voice.stats
        return (
            f"Последний вход {s.rate} Гц · очередь {s.queued} · потери блоков {s.lost} · сегмент {s.segment} · отброшено {s.dropped_segments}\n"
            f"VAD {s.start / 16000:.2f}–{s.end / 16000:.2f} с · имя {s.wake_score:.2f} · ASR {s.latency_ms:.0f} мс"
        )

    def option(self, form, title, key, default, values):
        v = self.db.get(key, default)
        if isinstance(values, list):
            widget = QComboBox()
            for item in values:
                widget.addItem(str(item), item)
            widget.setCurrentIndex(
                values.index(v) if v in values else values.index(default)
            )
            read = widget.currentData
        elif values:
            widget = QSpinBox()
            widget.setRange(*values)
            widget.setValue(v if type(v) is int else default)
            read = widget.value
        else:
            widget = QCheckBox()
            widget.setChecked(v is True)
            read = widget.isChecked
        self.options[key] = read
        form.addRow(title, widget)

    def apply(self):
        for key, get in self.options.items():
            self.db.set(key, get())
        self.plan.clear()
        self.use.setEnabled(False)
        self.work(
            self.voice.pool.unload,
            lambda _: self.report(
                "Сохранено. Настройки действуют со следующего запуска микрофона."
            ),
        )

    def forget(self):
        if (
            QMessageBox.question(
                self,
                "Аки",
                "Удалить персональную настройку имени?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            wake.clear(self.db)
            self.report("Шаблоны удалены. Профиль владельца сохранён.")

    def report(self, message):
        self.output.setPlainText(message)

    def work(self, fn, done, status="Выполняется…"):
        if self.busy:
            return
        self.busy = True
        self.tabs.setEnabled(False)
        self.quit_button.setText("Остановить")
        self.report(status)

        def finish(result=None, error=None):
            self.busy = False
            self.tabs.setEnabled(True)
            self.quit_button.setText("Закрыть")
            if self.cancel.is_set():
                self.reject()
            elif error:
                self.report(error)
            else:
                done(result)

        self.w.job(fn, finish, lambda message: finish(error=message), native=True)

    def reject(self):
        self.cancel.set()
        if self.busy:
            self.voice.pool.cancel()
            self.report("Останавливаю после текущего вычисления…")
            return
        self.clips.clear()
        self.names.clear()
        self.x = self.noise = None
        self.enrollment = []
        super().reject()

    def progress(self, message):
        self.w.bus.post.emit(
            lambda: (
                self.report(message) if self.busy and not self.cancel.is_set() else None
            )
        )

    def take(self, seconds, done):
        text = (
            self.prompt.text()
            if self.tabs.currentIndex() == 3
            else "Скажите контрольную фразу"
        )

        def started(rate):
            self.progress(f"Идёт запись · {seconds} с · {rate} Гц\n{text}")

        self.work(
            lambda: cal.record_clip(self.voice, seconds, self.cancel, started=started),
            done,
            "Открываю микрофон. Подождите…",
        )

    def inspect(self, result):
        self.x, self.rate = result
        self.report(
            lab.describe(self.x, self.rate)
            + "\n"
            + self.voice.profile.input_quality(self.x)[1]
        )

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Контрольная фраза", "", "WAV (*.wav)"
        )
        if path:
            self.work(lambda: lab.read_wav(path), self.inspect)

    def save_file(self):
        if self.x is None:
            return self.report("Сначала выберите запись.")
        path, _ = QFileDialog.getSaveFileName(self, "Новый WAV", "", "WAV (*.wav)")
        if path:
            try:
                lab.save_wav(path, self.x)
            except FileExistsError:
                return self.report("Выберите новое имя файла.")
            except OSError as exc:
                return self.report(str(exc))
            self.report("WAV сохранён.")

    def compare(self):
        if self.x is None:
            return self.report("Сначала выберите запись.")

        self.work(
            lambda: lab.compare(
                self.voice, self.w.engine, self.x, self.rate, self.cancel
            ),
            self.report,
            "Проверяю границы речи и сравниваю движки…",
        )

    def prompt_next(self):
        if self.noise is None:
            text = "Фон · 3 с тишины"
        elif len(self.names) < 10:
            text = f"Имя {len(self.names) + 1}/10 · «Аки» · {cal.NAME_PROMPTS[len(self.names)]} · 3 с"
        elif len(self.clips) < len(cal.TRAIN) + len(cal.HOLDOUT):
            n = len(self.clips)
            prompts, title = cal.TRAIN, "Настройка"
            if n >= len(cal.TRAIN):
                n -= len(cal.TRAIN)
                prompts, title = cal.HOLDOUT, "Контроль"
            text = f"{title} {n + 1}/{len(prompts)} · «{prompts[n]}» · 6 с"
            if "можешь пожалуйста" in prompts[n]:
                text += " · сделайте паузу после «пожалуйста»"
        else:
            text = "Записи готовы. Сравнение может занять несколько минут."
            self.next_button.setText("Сравнить")
        self.prompt.setText(text)

    def next_step(self):
        if len(self.clips) == len(cal.TRAIN) + len(cal.HOLDOUT):
            self.use.setEnabled(False)
            return self.work(
                lambda: cal.recommend(
                    self.voice.pool,
                    self.db,
                    self.noise,
                    self.names,
                    self.clips,
                    self.cancel,
                    self.progress,
                ),
                self.ranking,
                "Измеряю границы речи, паузы и чувствительность имени…",
            )

        def accept(pair):
            x, rate = pair
            summary = lab.describe(x, rate)
            self.report(summary)
            if self.noise is None:
                if lab.dbfs(x) > -35:
                    return self.report(
                        summary
                        + "\nГромкий фон. Уменьшите усиление или выберите другой вход и повторите запись."
                    )
                self.noise = x
            elif len(self.names) < 10:
                try:
                    wake._template(x)
                except ValueError as exc:
                    return self.report(summary + "\n" + str(exc))
                self.names.append(x)
                if len(self.names) == 10:
                    try:
                        lengths, _, threshold = wake._prepare(self.names)
                    except ValueError as exc:
                        self.names.clear()
                        self.prompt_next()
                        return self.report(str(exc))
                    self.save_names.setEnabled(True)
                    self.report(
                        f"Принято образцов имени {len(lengths)}/10 · базовый порог {threshold:.2f}. Продолжайте настройку или сохраните только имя."
                    )
            else:
                code, reason = self.voice.profile.input_quality(x)
                if (
                    code in ("INPUT_CLIPPED", "SILENCE")
                    or voiced_frames(x) < 10
                    or lab.dbfs(x) < lab.dbfs(self.noise) + 3
                ):
                    return self.report(
                        summary
                        + "\n"
                        + (reason if code != "INPUT_OK" else "Фраза теряется на фоне.")
                        + " Повторите запись."
                    )
                self.clips.append(x)
            self.prompt_next()

        self.take(3 if len(self.names) < 10 else 6, accept)

    def save_name(self):
        if (
            QMessageBox.question(
                self,
                "Образцы имени",
                "Заменить персональные образцы имени? Сохранятся только зашифрованные признаки. Профиль владельца и настройки движков останутся прежними.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            threshold = wake.calibrate(self.db, self.names)
        except Exception as exc:  # noqa: BLE001 - native failures can include private paths
            return self.report(f"Не удалось сохранить имя · {type(exc).__name__}")
        self.report(f"Имя сохранено · базовый порог {threshold:.2f}.")

    def ranking(self, result):
        self.plan, scores, lines, self.enrollment = result
        lines = list(lines)
        for key, pair in scores.items():
            if isinstance(pair, str):
                lines.append(key + " · " + pair)
                continue
            train, test = pair
            control = (
                test.get("error")
                or f"WER {test['wer']:.1%} CER {test['cer']:.1%} P50 {test['p50']:.0f} мс"
            )
            lines.append(
                f"{key} · прогрев с загрузкой {train['warm_ms']:.0f} мс · настройка WER {train['wer']:.1%} P50 {train['p50']:.0f} мс RTF {train['rtf']:.2f} · контроль {control}"
            )
        if "stt_calibrated" not in self.plan:
            lines.append("Недостаточно данных для выбора движка.")
        self.report(self.preview() + "\n\n" + "\n".join(lines))
        self.use.setEnabled(bool(self.plan))

    def preview(self):
        labels = {
            "stt_calibrated": "Основной движок в авторежиме",
            "stt_primary": "Режим выбора",
            "stt_backup": "Резервный движок",
            "min_voice_ms": "Минимум речи, мс",
            "command_pause_ms": "Пауза, мс",
            "wake_sensitivity": "Чувствительность имени",
            "stt_threads": "Потоки Whisper",
            "highpass": "Ослаблять гул ниже 70 Гц",
        }
        changes = [
            f"{labels[k]} · {'да' if v is True else v}" for k, v in self.plan.items()
        ]
        if self.enrollment:
            changes.append(
                "Заменить персональные образцы имени. Сохранятся только зашифрованные признаки."
            )
        return "Рекомендация\n" + "\n".join(changes) if changes else "Нет рекомендаций."

    def adopt(self):
        if (
            not self.plan
            or QMessageBox.question(
                self,
                "Применить настройки?",
                self.preview(),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            if self.enrollment:
                wake.calibrate(self.db, self.enrollment)
            for key, value in self.plan.items():
                self.db.set(key, value)
        except Exception as exc:  # noqa: BLE001 - native failures can include private paths
            return self.report(
                f"Настройки сохранены не полностью · {type(exc).__name__}"
            )
        self.accept()
