"""Guided RAM-only voice setup and independent WAV inspection."""

from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QComboBox,
    QFormLayout,
    QSpinBox,
    QCheckBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QPlainTextEdit,
    QFileDialog,
    QMessageBox,
)

from . import calibration as cal, lab, wake
from ..core import clean, activate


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
        self.best = None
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
                self.option(
                    form, "Фильтр низких частот до 70 Гц", "highpass", False, None
                )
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
                "Проверьте выбранный вход в разделе «Голос». После нажатия дождитесь начала записи. Отдельно скажите имя 10 раз, затем прочитайте 15 фраз и 4 контрольные. Прервать можно в любой момент.",
                "muted",
                True,
            )
        )
        self.prompt = label("", "tag", True)
        form.addWidget(self.prompt)
        self.next_button = button("Записать", self.next_step, "chip")
        form.addWidget(self.next_button)
        self.use = button("Применить рекомендацию", self.adopt, "chip")
        self.use.setEnabled(False)
        form.addWidget(self.use)
        form.addStretch()
        self.noise = None
        self.prompt_next()
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output)
        self.quit_button = button("Закрыть", self.reject, "chip")
        layout.addWidget(self.quit_button)
        self.report(self.stats())

    def stats(self):
        s = self.voice.stats
        return (
            f"Последний вход {s.rate} Гц · очередь {s.queued} · потери {s.lost} · сегмент {s.segment}\n"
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

        self.w.job(fn, finish, lambda message: finish(error=message))

    def reject(self):
        self.cancel.set()
        if self.busy:
            self.voice.pool.cancel()
            self.report("Останавливаю после текущего вычисления…")
            return
        self.clips.clear()
        self.names.clear()
        self.x = None
        super().reject()

    def take(self, seconds, done):
        self.work(
            lambda: cal.record_clip(self.voice, seconds, self.cancel),
            done,
            f"Идёт запись · {seconds} с",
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

        def run():
            d = wake.Detector(self.db)
            score = 0
            for i in range(0, len(self.x) - 511, 512):
                d.feed(self.x[i : i + 512])
                score = max(score, d.last_score)
            lines = [
                lab.describe(self.x, self.rate),
                f"Имя {score:.2f} / {d.threshold:.2f}"
                if d.enabled
                else "Имя без калибровки",
            ]
            for k, item in self.voice.pool.compare(self.x).items():
                text = item["text"]
                normalized = clean(activate(text, True))
                skill, _ = self.w.engine.match(normalized)
                lines.append(
                    f"{k} · {item['ms']:.0f} мс · {item['error'] or text or 'пусто'} → {normalized} · {skill.name if skill else 'не определено'}"
                )
            return "\n".join(lines)

        self.work(run, self.report)

    def prompt_next(self):
        if self.noise is None:
            text = "Фон · 3 с тишины"
        elif len(self.names) < 10:
            text = f"Имя {len(self.names) + 1}/10 · «Аки» · {cal.NAME_PROMPTS[len(self.names)]} · 3 с"
        elif len(self.clips) < 19:
            n = len(self.clips)
            text = (
                "Контроль" if n >= 15 else "Настройка"
            ) + f" {n + 1}/19 · «{(cal.TRAIN + cal.HOLDOUT)[n]}» · 6 с"
        else:
            text = "Записи готовы. Сравнение может занять несколько минут."
            self.next_button.setText("Сравнить")
        self.prompt.setText(text)

    def next_step(self):
        if len(self.clips) == 19:
            return self.work(
                lambda: cal.compare_set(self.voice.pool, self.clips, self.cancel),
                self.ranking,
            )

        def accept(pair):
            x, rate = pair
            self.report(lab.describe(x, rate))
            if self.noise is None:
                self.noise = lab.dbfs(x)
                if self.noise > -35:
                    self.report(
                        "Велика громкость фона. Уменьшите усиление или выберите другой вход."
                    )
            elif len(self.names) < 10:
                try:
                    wake._template(x)
                    if len(self.names) == 9:
                        threshold = wake.calibrate(self.db, [*self.names, x])
                        self.report(
                            f"Имя настроено. Порог {threshold:.2f}. Для фраз делайте естественные паузы."
                        )
                except Exception as exc:
                    return self.report(str(exc))
                self.names.append(x)
            else:
                code, reason = self.voice.profile.input_quality(x)
                if code in ("INPUT_CLIPPED", "SILENCE") or lab.dbfs(x) < self.noise + 3:
                    return self.report(reason + " Повторите фразу ближе к микрофону.")
                self.clips.append(x)
            self.prompt_next()

        self.take(3 if len(self.names) < 10 else 6, accept)

    def ranking(self, result):
        self.best, scores = result
        lines = []
        for key, pair in scores.items():
            if isinstance(pair, str):
                lines.append(key + " · " + pair)
                continue
            train, test = pair
            lines.append(
                f"{key} · настройка WER {train['wer']:.1%} · P50 {train['p50']:.0f} мс · контроль WER {test['wer']:.1%} CER {test['cer']:.1%}"
            )
        self.report(
            "\n".join(lines)
            + "\nРекомендация · "
            + (self.best or "недостаточно данных")
        )
        self.use.setEnabled(bool(self.best))

    def adopt(self):
        self.db.set("stt_calibrated", self.best)
        self.db.set("stt_primary", "auto")
        self.accept()
