"""Validated flat scenarios. No scripts, nested scenarios, or model dispatch."""

import time, re, json, shutil
import psutil
from .core import clean
from .storage import SECRET
from .hotkeys import parse

CONDITIONS = ["Всегда", "ЦП ниже 80%", "Свободно больше 5 ГБ", "Только днём"]
ALLOWED = {
    "time",
    "date",
    "status",
    "youtube",
    "app",
    "volume",
    "sound",
    "media",
    "timer",
    "eco",
    "brightness",
    "search",
}


def validate(e, d):
    def valid_text(x, n=100):
        return (
            type(x) == str
            and 0 < len(x.strip()) <= n
            and not SECRET.search(x)
            and "\n" not in x
        )

    if type(d) != dict or set(d) != {
        "name",
        "phrases",
        "steps",
        "reply",
        "hotkey",
        "condition",
    }:
        raise ValueError("Неверная структура сценария.")
    if (
        not valid_text(d["name"])
        or type(d["phrases"]) != list
        or not 1 <= len(d["phrases"]) <= 10
        or not all(valid_text(x) and clean(x) for x in d["phrases"])
    ):
        raise ValueError("Проверьте название и фразы.")
    if (
        d["condition"] not in CONDITIONS
        or d["reply"] != ""
        and not valid_text(d["reply"], 250)
        or type(d["hotkey"]) != str
    ):
        raise ValueError("Проверьте ответ и условие.")
    if d["hotkey"]:
        parse(d["hotkey"])
    if type(d["steps"]) != list or not 1 <= len(d["steps"]) <= 20:
        raise ValueError("Нужно от 1 до 20 действий.")
    delay = 0
    for step in d["steps"]:
        if not valid_text(step, 200):
            raise ValueError("Некорректный шаг.")
        if m := re.fullmatch(r"ждать (\d{1,2})", step):
            delay += int(m[1])
            continue
        sk, _ = e.match(step)
        if not sk or sk.name not in ALLOWED or sk.level != 1:
            raise ValueError("Недопустимое действие • " + step)
    if delay > 30:
        raise ValueError("Суммарная задержка не больше 30 секунд.")
    return d


class Scenarios:
    def __init__(self, e):
        self.e = e
        self.refresh()

    def all(self):
        return self.e.db.get("scenarios", {})

    def refresh(self):
        self.e.skills.pop("scenario", None)
        phrases = [
            re.escape(clean(p)) for d in self.all().values() for p in d["phrases"]
        ]
        if phrases:
            self.e.register(
                "scenario",
                "|".join(phrases),
                self.run,
                next(iter(self.all().values()))["phrases"][0],
            )

    def save(self, d):
        validate(self.e, d)
        items = self.all()
        for p in d["phrases"]:
            sk, _ = self.e.match(p)
            if (
                sk
                and sk.name != "scenario"
                or any(
                    clean(p) in [clean(x) for x in s["phrases"]]
                    for n, s in items.items()
                    if n != d["name"]
                )
            ):
                raise ValueError("Фраза уже занята • " + p)
        items[d["name"]] = d
        self.e.db.set("scenarios", items)
        self.refresh()

    def remove(self, name):
        items = self.all()
        items.pop(name, None)
        self.e.db.set("scenarios", items)
        self.refresh()

    def run(self, m, source, depth):
        if depth:
            return "Вложенные сценарии запрещены."
        d = next(s for s in self.all().values() if m[0] in map(clean, s["phrases"]))
        validate(self.e, d)
        condition = CONDITIONS.index(d["condition"])
        if (
            condition == 1
            and psutil.cpu_percent(0.1) >= 80
            or condition == 2
            and shutil.disk_usage(self.e.db.root).free < 5 * 1024**3
            or condition == 3
            and not 7 <= time.localtime().tm_hour < 23
        ):
            return "Условие не выполнено."
        results = []
        for step in d["steps"]:
            if self.e.cancel.is_set():
                return "\n".join(results + ["Отменено."])
            if step.startswith("ждать "):
                if self.e.cancel.wait(int(step[6:])):
                    return "\n".join(results + ["Отменено."])
            else:
                results.append(self.e.single(step, source, depth + 1))
        if d["reply"] and all(
            not r.startswith(("Не удалось", "Недоступно", "Отменено")) for r in results
        ):
            results.append(d["reply"])
        return "\n".join(results)


def editor(w):
    from PySide6.QtWidgets import (
        QLineEdit,
        QListWidget,
        QComboBox,
        QFileDialog,
        QMessageBox,
    )
    from .ui import row, button, label
    from pathlib import Path

    sc = w.scenarios
    l = w.pages[3]
    pick = QComboBox()
    title, phrases, reply, key, step = [QLineEdit() for _ in range(5)]
    for obj, hint in zip(
        [title, phrases, reply, key, step],
        [
            "Название",
            "Фразы через запятую",
            "Ответ после выполнения",
            "Ctrl+Alt+G",
            "Команда или «ждать 2»",
        ],
    ):
        obj.setPlaceholderText(hint)
    condition = QComboBox()
    condition.addItems(CONDITIONS)
    steps = QListWidget()
    steps.setDragDropMode(QListWidget.InternalMove)
    steps.setMinimumHeight(155)

    def update(name=""):
        pick.blockSignals(True)
        pick.clear()
        pick.addItem("Новый сценарий")
        pick.addItems(list(sc.all()))
        pick.setCurrentIndex(max(0, pick.findText(name)))
        pick.blockSignals(False)
        load()

    def load():
        d = sc.all().get(pick.currentText(), {})
        title.setText(d.get("name", ""))
        phrases.setText(", ".join(d.get("phrases", [])))
        key.setText(d.get("hotkey", ""))
        condition.setCurrentText(d.get("condition", CONDITIONS[0]))
        reply.setText(d.get("reply", ""))
        steps.clear()
        steps.addItems(d.get("steps", []))

    def collect():
        return validate(
            w.engine,
            dict(
                name=title.text().strip(),
                phrases=[x.strip() for x in phrases.text().split(",")],
                reply=reply.text(),
                hotkey=key.text(),
                condition=condition.currentText(),
                steps=[steps.item(i).text() for i in range(steps.count())],
            ),
        )

    def act(op):
        try:
            if op == "remove":
                if not pick.currentIndex():
                    return
                sc.remove(pick.currentText())
                update()
            elif op == "import":
                f = QFileDialog.getOpenFileName(w, "Импорт", "", "JSON (*.json)")[0]
                if not f:
                    return
                if Path(f).stat().st_size > 32000:
                    raise ValueError("Файл слишком велик.")
                d = validate(w.engine, json.loads(Path(f).read_text(encoding="utf-8")))
                if (
                    QMessageBox.question(
                        w,
                        "Сохранить или заменить сценарий?",
                        json.dumps(d, ensure_ascii=False, indent=2),
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    != QMessageBox.Yes
                ):
                    return
                sc.save(d)
                update(d["name"])
            elif op == "export":
                d = collect()
                f = QFileDialog.getSaveFileName(
                    w, "Экспорт", "scenario.json", "JSON (*.json)"
                )[0]
                if f:
                    Path(f).write_text(
                        json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
            else:
                d = collect()
                sc.save(d)
                update(d["name"])
                if op == "run":
                    w.navigate(0)
                    w.submit(d["phrases"][0])
            w.setup_hotkeys()
            w.refresh()
        except Exception as ex:
            w.error(str(ex))

    def add():
        if step.text().strip():
            steps.addItem(step.text().strip())
            step.clear()

    pick.currentIndexChanged.connect(load)
    step.returnPressed.connect(add)
    l.addWidget(
        row(
            pick,
            button("Удалить", lambda: act("remove")),
            None,
            button("Импорт JSON", lambda: act("import")),
            button("Экспорт", lambda: act("export")),
        )
    )
    l.addWidget(row(title, phrases))
    l.addWidget(row(condition, key))
    l.addWidget(label("ПОРЯДОК ДЕЙСТВИЙ  •  ПЕРЕТАСКИВАЙТЕ СТРОКИ", "tag"))
    l.addWidget(steps)
    l.addWidget(
        row(
            step,
            button("Добавить", add),
            button("Убрать", lambda: steps.takeItem(steps.currentRow())),
        )
    )
    l.addWidget(reply)
    l.addWidget(
        row(
            button("Сохранить", lambda: act("save"), "action"),
            button("Сохранить и запустить", lambda: act("run")),
            None,
        )
    )
    update()
