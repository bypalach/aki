"""Parse local Russian dates and times, including words returned by offline ASR."""

from datetime import datetime, timedelta
import re
from .basic import NUM, number

GENITIVE = "первого второго третьего четвертого пятого шестого седьмого восьмого девятого десятого одиннадцатого двенадцатого".split()


PERIODS = {
    "четверть часа": 900,
    "полчаса": 1800,
    "половину часа": 1800,
    "пол часа": 1800,
    "полтора часа": 5400,
    "полторы минуты": 90,
    "час": 3600,
    "минуту": 60,
    "секунду": 1,
}
DURATION = re.compile(
    r"(?:(?P<fixed>"
    + "|".join(PERIODS)
    + r")|(?P<n>\d{1,7}|[а-я]+(?: [а-я]+)??) (?P<unit>секунд[уы]?|минут[уы]?|час(?:а|ов)?))(?= |$)"
)


def parse_duration(text):
    """A local interval followed optionally by the reminder body, never a command."""
    text = " ".join(text.split())
    remaining = text.lower().replace("ё", "е")
    total = 0
    previous = 86400
    for _ in range(3):
        piece = remaining.removeprefix("и ") if total else remaining
        m = DURATION.match(piece)
        if not m:
            break
        if m["fixed"]:
            duration = PERIODS[m["fixed"]]
            scale = 3600 if duration >= 900 else (60 if duration >= 60 else 1)
        else:
            scale = {"с": 1, "м": 60, "ч": 3600}[m["unit"][0]]
            try:
                n = int(m["n"]) if m["n"].isdigit() else number(m["n"])
            except ValueError:
                if total:
                    break
                raise ValueError("Назовите длительность, например пять минут.")
            duration = n * scale
        if scale >= previous or not duration:
            raise ValueError("Уточните интервал, например час и пять минут.")
        total += duration
        remaining = piece[m.end() :].lstrip()
        previous = scale
    if not 1 <= total <= 31536000:
        raise ValueError("Интервал от секунды до года.")
    return total, text[len(text) - len(remaining) :]


def parse_clock(text):
    text = " ".join(text.lower().replace("ё", "е").split())
    when = re.search(r" (утра|дня|вечера|ночи)$", text)
    if when:
        text = text[: when.start()]
    text = re.sub(r"\s+минут(?:а|у|ы)?$", "", text)
    if text in ("полдень", "полночь"):
        h, m = (12, 0) if text == "полдень" else (0, 0)
    elif hours := re.fullmatch(r"(.+?) час(?:а|ов)?(?: (.+))?", text):
        h = number(hours[1])
        m = number((hours[2] or "ноль").removeprefix("ноль "))
    elif half := re.fullmatch(r"(?:половина |половину |пол ?)([а-я]+)", text):
        if half[1] not in GENITIVE:
            raise ValueError("Уточните время.")
        h, m = GENITIVE.index(half[1]), 30
    elif numeric := re.fullmatch(r"(\d{1,2})(?:[: ](\d{1,2}))?", text):
        h, m = int(numeric[1]), int(numeric[2] or "0")
    else:
        parts = text.split()
        if not parts or len(parts) > 5:
            raise ValueError("Назовите время, например семь часов тридцать минут.")
        splits = (
            [2, 1]
            if parts[0] == "двадцать"
            and len(parts) > 1
            and 1 <= NUM.get(parts[1], 0) <= 3
            else [1]
        )
        for split in splits:
            try:
                h = number(" ".join(parts[:split]))
                rest = parts[split:]
                if len(rest) == 2 and rest[0] == "ноль":
                    rest = rest[1:]
                m = number(" ".join(rest)) if rest else 0
                if h < 24 and m < 60:
                    break
            except ValueError:
                continue
        else:
            raise ValueError("Нужны часы от 0 до 23 и минуты от 0 до 59.")
    if not 0 <= h < 24 or not 0 <= m < 60:
        raise ValueError("Нужны часы от 0 до 23 и минуты от 0 до 59.")
    if when:
        if h > 12:
            raise ValueError("Уточните время суток.")
        if when[1] in ("дня", "вечера"):
            h = h % 12 + 12
        elif h == 12:
            h = 0
    return h, m


def next_time(day, value, now=None):
    now = now or datetime.now()
    h, m = parse_clock(value)
    due = (
        now
        + timedelta(days={None: 0, "сегодня": 0, "завтра": 1, "послезавтра": 2}[day])
    ).replace(hour=h, minute=m, second=0, microsecond=0)
    if due <= now:
        if day:
            raise ValueError("Это время уже прошло. Укажите будущее время.")
        due += timedelta(days=1)
    return due.timestamp()


def split_clock(text):
    parts = text.split()
    i = 0
    units = {
        "утра",
        "дня",
        "вечера",
        "ночи",
        "час",
        "часа",
        "часов",
        "минута",
        "минут",
        "минуты",
        "минуту",
        "полдень",
        "полночь",
        "половина",
        "половину",
        "пол",
        *GENITIVE,
        *("пол" + w for w in GENITIVE),
    }
    for token in parts:
        word = token.rstrip(",")
        if (
            word not in NUM
            and word not in units
            and not re.fullmatch(r"\d{1,2}(?::\d{1,2})?", word)
        ):
            break
        i += 1
        if token.endswith(","):
            break
    return " ".join(parts[:i]).rstrip(","), " ".join(parts[i:])


def edit_appointment(parent, text="", due=None):
    """Modal date picker. Return nothing on cancel or (plain text, local timestamp)."""
    from PySide6.QtWidgets import (
        QDialog,
        QDialogButtonBox,
        QDateTimeEdit,
        QPlainTextEdit,
        QLabel,
        QVBoxLayout,
    )
    from PySide6.QtCore import QDateTime, QLocale, Qt

    dialog = QDialog(parent)
    dialog.setWindowTitle("Напоминание")
    dialog.setMinimumWidth(415)
    layout = QVBoxLayout(dialog)
    caption = QLabel("Дата и местное время")
    layout.addWidget(caption)
    initial = (
        QDateTime.fromSecsSinceEpoch(int(due))
        if due
        else QDateTime.currentDateTime().addSecs(3600)
    )
    when = QDateTimeEdit(initial)
    when.setLocale(QLocale(QLocale.Russian, QLocale.Russia))
    when.setDisplayFormat("dd.MM.yyyy  HH:mm:ss")
    when.setCalendarPopup(True)
    layout.addWidget(when)
    body = QPlainTextEdit(text)
    body.setPlaceholderText("О чём напомнить?")
    layout.addWidget(body)
    message = QLabel()
    message.setTextFormat(Qt.PlainText)
    message.setObjectName("tag")
    layout.addWidget(message)
    controls = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    controls.button(QDialogButtonBox.Save).setText("Сохранить")
    controls.button(QDialogButtonBox.Cancel).setText("Отмена")
    controls.rejected.connect(dialog.reject)

    def validate():
        if not body.toPlainText().strip():
            message.setText("Введите текст.")
        elif when.dateTime() <= QDateTime.currentDateTime():
            message.setText("Выберите будущее время.")
        else:
            dialog.accept()

    controls.accepted.connect(validate)
    layout.addWidget(controls)
    if dialog.exec() == QDialog.Accepted:
        return body.toPlainText().strip(), when.dateTime().toSecsSinceEpoch()
    return None
