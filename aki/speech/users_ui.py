"""Optional local users. A new guest is disabled until explicitly granted access."""

from threading import Event

from PySide6.QtWidgets import QComboBox, QDialog, QMessageBox, QPushButton, QSpinBox

from ..profile import DEFAULT_THRESHOLD, GUEST_SLOTS, GuestProfile, Profile


class UsersDialog(QDialog):
    def __init__(self, window):
        from ..ui import button, column, label, row

        super().__init__(window)
        self.host = window
        self.setWindowTitle("AKI  •  Дополнительные голоса")
        self.setProperty("transitions", window.property("transitions"))
        self.resize(650, 480)
        self.cancel = Event()
        self.busy = False
        layout = column(self, padding=22)
        layout.addWidget(label("Дополнительные голоса", "title"))
        layout.addWidget(
            label(
                "При включённой проверке владельца дополнительный голос может спросить "
                "в фоне «Аки, который час?» или «Аки, какая сегодня дата?». "
                "Для остальных команд по-прежнему нужен владелец.",
                "muted",
                True,
            )
        )
        self.slot = QComboBox()
        self.slot.setAccessibleName("Номер голоса")
        for index in GUEST_SLOTS:
            self.slot.addItem(f"Голос {index}", index)
        self.threshold = QSpinBox()
        self.threshold.setAccessibleName("Порог совпадения")
        self.threshold.setRange(DEFAULT_THRESHOLD, 95)
        self.threshold.setSuffix(" %")
        layout.addWidget(
            row(self.slot, None, label("Порог совпадения"), self.threshold)
        )
        layout.addWidget(
            label(
                "Используется более строгий из двух порогов — этого голоса и владельца. "
                "Для нового голоса запишите три фразы по 7 секунд. "
                "В Windows сохраняются только защищённые образцы WeSpeaker.",
                "muted",
                True,
            )
        )
        self.status = label("", "muted", True)
        self.hint = label("", "", True)
        layout.addWidget(self.status)
        layout.addWidget(self.hint)
        layout.addStretch()
        self.record = button("Записать", self.take, "primary")
        self.enable = button("Разрешить", self.grant, "primary")
        self.disable = button("Отключить", self.revoke)
        self.remove = button("Удалить", self.delete, "destructive")
        self.exit_button = button("Закрыть", self.reject)
        layout.addWidget(
            row(
                self.record,
                self.enable,
                self.disable,
                self.remove,
                None,
                self.exit_button,
            )
        )
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)
        self.slot.currentIndexChanged.connect(self.select)
        self.select()
        self.finished.connect(self.dispose)

    def dispose(self):
        self.cancel.set()
        self.guest.discard_samples()
        self.deleteLater()

    def select(self):
        self.guest = GuestProfile(self.host.db, self.slot.currentData())
        self.refresh()

    def refresh(self, message=""):
        enabled, threshold = self.guest.settings()
        self.threshold.setValue(threshold)
        exists = self.guest.path.exists() or self.guest.path.is_symlink()
        self.record.setVisible(not exists)
        self.threshold.setEnabled(exists)
        self.enable.setVisible(exists)
        self.disable.setVisible(exists and enabled)
        self.remove.setVisible(exists)
        self.enable.setText("Сохранить порог" if enabled else "Разрешить")
        step = len(self.guest.samples)
        self.record.setText(f"Записать фразу {step + 1} из 3")
        self.hint.setText("" if exists else self.host.enrollment_hint(step))
        if not exists:
            default = "Свободный профиль. Прочитайте фразу после нажатия кнопки."
        else:
            default = "Доступ разрешён." if enabled else "Доступ выключен."
        self.status.setText(message or default)

    def confirm(self, text):
        return (
            QMessageBox.question(
                self,
                "Дополнительный голос",
                text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def run(self, task, done):
        self.busy = True
        self.cancel.clear()
        self.exit_button.setText("Отмена")
        controls = (
            self.slot,
            self.threshold,
            self.record,
            self.enable,
            self.disable,
            self.remove,
        )
        for item in controls:
            item.setEnabled(False)

        def finish(value=None, error=None):
            self.busy = False
            for item in controls:
                item.setEnabled(True)
            self.exit_button.setText("Закрыть")
            if self.cancel.is_set():
                self.reject()
                return
            self.refresh(error or done(value))

        self.host.job(task, finish, lambda message: finish(error=message), native=True)

    def reject(self):
        if self.busy:
            self.cancel.set()
            self.status.setText("Останавливаю проверку…")
            return
        super().reject()

    def take(self):
        voice = self.host.voice
        if voice.capture and voice.capture.is_alive() or voice.playing.is_set():
            self.status.setText("Сначала остановите прослушивание и озвучку.")
            return
        if not self.host.db.get("verify", True):
            self.status.setText("Сначала включите проверку владельца.")
            return
        if not self.guest.samples and not self.confirm(
            "Говорящий согласен записать три фразы и сохранить защищённый "
            "профиль на этом компьютере? Доступ включается отдельно."
        ):
            return
        self.status.setText("Записываю 7 секунд, затем проверяю качество фразы…")

        def work():
            from .calibration import record_clip

            owner = Profile(self.host.db)
            if not owner.present() or owner.legacy():
                raise ValueError("Сначала зарегистрируйте владельца WeSpeaker.")
            audio, _ = record_clip(voice, 7, self.cancel)
            if self.cancel.is_set():
                raise InterruptedError("Запись отменена.")
            result = voice.recognize(audio, "enroll")
            if self.cancel.is_set():
                raise InterruptedError("Запись отменена.")
            return self.guest.enroll(audio, result)

        self.run(
            work,
            lambda count: (
                "Профиль сохранён. Нажмите «Разрешить» для включения."
                if count == 3
                else "Образец принят. Запишите следующую фразу."
            ),
        )

    def grant(self):
        if not self.confirm(
            f"Разрешить профилю «{self.slot.currentText()}» спрашивать время и дату?"
        ):
            return
        threshold = self.threshold.value()
        self.run(
            lambda: self.guest.configure(True, threshold),
            lambda _: "Доступ разрешён.",
        )

    def revoke(self):
        self.guest.configure(False, self.threshold.value())
        self.refresh()

    def delete(self):
        if self.confirm(f"Удалить только «{self.slot.currentText()}»?"):
            self.run(self.guest.reset, lambda _: "Дополнительный профиль удалён.")
