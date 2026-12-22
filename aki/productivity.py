"""Local planner, bounded arithmetic and unit conversion."""

import ast, operator, random, time, math, re
from datetime import datetime
from .planning import next_time, split_clock, parse_duration
from .basic import number, choices, NUM
from .hardware import MODES
from .russian import noun, words

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def calculate(expr):
    for a, b in [
        ("плюс", "+"),
        ("минус", "-"),
        ("умножить на", "*"),
        ("разделить на", "/"),
        ("в степени", "**"),
        ("^", "**"),
        (",", "."),
    ]:
        expr = expr.replace(a, b)
    if len(expr) > 160:
        raise ValueError("Слишком длинное выражение.")

    expr = re.sub(r"[а-я]+(?: [а-я]+)?", lambda m: str(number(m[0])), expr)

    def visit(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            v = n.value
        elif isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            v = OPS[type(n.op)](visit(n.operand))
        elif isinstance(n, ast.BinOp) and type(n.op) in OPS:
            a, b = visit(n.left), visit(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 10:
                raise ValueError("Слишком большая степень.")
            v = OPS[type(n.op)](a, b)
        else:
            raise ValueError("Допустимы только числа и операции.")
        if isinstance(v, complex) or abs(v) > 1e18 or not math.isfinite(v):
            raise ValueError("Результат вне диапазона.")
        return v

    try:
        return str(visit(ast.parse(expr.strip(), mode="eval").body))
    except (ArithmeticError, SyntaxError):
        raise ValueError("Проверьте выражение и деление на ноль.")


UNITS = [
    {"км": 1000, "м": 1, "см": 0.01, "мм": 0.001, "мили": 1609.344},
    {"кг": 1000, "г": 1, "мг": 0.001},
    {"ч": 3600, "мин": 60, "сек": 1},
    {"л": 1000, "мл": 1},
]


UNIT_NAMES = {
    "км": "километр километра километров километры",
    "м": "метр метра метров метры",
    "см": "сантиметр сантиметра сантиметров сантиметры",
    "мм": "миллиметр миллиметра миллиметров миллиметры",
    "мили": "миля милю миль",
    "кг": "килограмм килограмма килограммов килограммы",
    "г": "грамм грамма граммов граммы",
    "мг": "миллиграмм миллиграмма миллиграммов миллиграммы",
    "ч": "час часа часов часы",
    "мин": "минута минуту минуты минут",
    "сек": "секунда секунду секунды секунд",
    "л": "литр литра литров литры",
    "мл": "миллилитр миллилитра миллилитров миллилитры",
}
ABBR = {word: name for name, forms in UNIT_NAMES.items() for word in forms.split()}
AMOUNT = (
    r"(?:\d{1,9}(?:[.,]\d{1,8})?|(?:"
    + choices(NUM)
    + ")(?: (?:"
    + choices(NUM)
    + "))?)"
)


# Keep case handling local to «от ... до ...», never rewrite user text.
def _bounds():
    bounds = {words(i): i for i in range(101)}
    units = (
        "нуля одного двух трех четырех пяти шести семи восьми девяти десяти "
        "одиннадцати двенадцати тринадцати четырнадцати пятнадцати "
        "шестнадцати семнадцати восемнадцати девятнадцати"
    ).split()
    tens = "двадцати тридцати сорока пятидесяти шестидесяти семидесяти восьмидесяти девяноста".split()
    bounds.update({word: i for i, word in enumerate(units)})
    for i, ten in enumerate(tens, 2):
        bounds[ten] = 10 * i
        for j in range(1, 10):
            bounds[f"{ten} {units[j]}"] = i * 10 + j
    bounds["ста"] = 100
    return bounds


BOUNDS = _bounds()
BOUND = r"(\d{1,9}|" + choices(BOUNDS) + ")"


def random_range(m):
    def value(raw):
        return int(raw) if raw.isdigit() else BOUNDS[raw]

    low, high = (value(m[1]), value(m[2])) if m[1] else (1, 100)
    if low > high:
        raise ValueError("Нижняя граница больше верхней. Уточните диапазон.")
    return str(random.randint(low, high))


def convert(m):
    n = float(m[1].replace(",", ".")) if m[1][0].isdigit() else number(m[1])
    a, b = (ABBR.get(unit, unit) for unit in (m[2], m[3]))
    for group in UNITS:
        if a in group and b in group:
            return f"{n * group[a] / group[b]:g} {b}"
    raise ValueError("Проверьте единицы измерения.")


def quiet(db, hour):
    a, b = db.get("quiet_start", 23), db.get("quiet_end", 7)
    return db.get("quiet", False) or (
        a <= hour < b if a <= b else hour >= a or hour < b
    )


def install(e):
    r = e.register
    db = e.db

    def alarm(due, text):
        db.add("alarm", text, due)
        return "Напомню " + datetime.fromtimestamp(due).strftime("%d.%m %H:%M:%S") + "."

    def timer(m):
        duration, subject = parse_duration(m[1])
        return alarm(time.time() + duration, subject or "Таймер завершён.")

    def timer_info(m):
        timers = [r for r in db.rows("alarm") if r[1] == "Таймер завершён."]
        if not timers:
            return "Активных таймеров нет."
        if m[0].startswith("отмени"):
            db.remove("alarm", timers[0][0])
            return "Последний таймер отменён."
        left = max(0, math.ceil(min(r[2] for r in timers) - time.time()))
        h, rest = divmod(left, 3600)
        minutes, seconds = divmod(rest, 60)
        parts = [
            f"{n} {noun(n, forms)}"
            for n, forms in (
                (h, ("час", "часа", "часов")),
                (minutes, ("минута", "минуты", "минут")),
                (seconds, ("секунда", "секунды", "секунд")),
            )
            if n
        ]
        return "До ближайшего таймера " + (" ".join(parts) or "0 секунд") + "."

    def clock(m):
        return alarm(next_time(m[1], m[2]), "Будильник")

    def appointment(m):
        clock_text, subject = split_clock(m[2])
        if not subject:
            raise ValueError("Скажите, о чём напомнить.")
        return alarm(next_time(m[1], clock_text), subject)

    def add(kind, m):
        db.add(kind, m[1])
        return "Записано."

    def show(kind):
        return "\n".join(v for _, v, *_ in db.rows(kind)) or "Список пуст."

    def light(m):
        db.set("mode", MODES[0])
        return "Включён экономичный режим."

    r(
        "eco",
        "(?:включи )?(?:режим минимальной нагрузки|экономичный режим)",
        light,
        "Включи экономичный режим",
    )
    r(
        "calc",
        r"(?:сколько будет|посчитай|вычисли) (?!слова\b)(.+)",
        lambda m: calculate(m[1]),
        "Посчитай (2 + 3) * 4",
    )
    r(
        "convert",
        r"(?:переведи|конвертируй) (" + AMOUNT + r") ([а-я]+) в ([а-я]+)",
        convert,
        "Переведи 5 км в м",
    )
    r(
        "random",
        rf"(?:назови )?случайное число(?: от {BOUND} до {BOUND})?",
        random_range,
        "Случайное число от 1 до 10",
    )
    r(
        "timer",
        r"(?:(?:поставь|запусти|установи) )?(?:таймер(?: на)?|напомни(?: мне)? через) (.+)",
        timer,
        "Напомни через 10 минут сделать перерыв",
    )
    r(
        "timer_status",
        r"сколько (?:времени )?осталось (?:на таймере|до таймера)|покажи таймер",
        timer_info,
        "Сколько осталось на таймере?",
        remote=False,
    )
    r(
        "cancel_timer",
        r"отмени (?:последний )?таймера?",
        timer_info,
        "Отмени последний таймер",
        2,
    )
    r(
        "alarm",
        r"(?:(?:поставь|установи) )?будильник (?:на )?(?:(сегодня|завтра|послезавтра) )?(?:в )?(.+)",
        clock,
        "Будильник на семь тридцать",
    )
    r(
        "appointment",
        r"напомни (?:мне )?(?:(сегодня|завтра|послезавтра) )?в (.+)",
        appointment,
        "Напомни завтра в 14:30 проверить проект",
        remote=False,
    )
    r(
        "note",
        r"(?:запиши заметку|заметка|создай заметку) (.+)",
        lambda m: add("note", m),
        "Заметка купить хлеб",
        remote=False,
    )
    r(
        "task",
        r"(?:добавь задачу|задача) (.+)",
        lambda m: add("task", m),
        "Добавь задачу проверить почту",
        remote=False,
    )
    r(
        "notes",
        "покажи заметки|мои заметки",
        lambda m: show("note"),
        "Покажи заметки",
        remote=False,
    )
    r(
        "tasks",
        "покажи задачи|список задач|мои задачи",
        lambda m: show("task"),
        "Список задач",
        remote=False,
    )
    r(
        "done",
        r"(?:покажи )?выполненные задачи",
        lambda m: show("done"),
        "Выполненные задачи",
        remote=False,
    )

    def finish(m):
        done = m[1] == "заверши"
        rows = [
            i
            for i, text, *_ in db.rows("task" if done else "done")
            if text.strip().lower().replace("ё", "е").rstrip(".!?") == m[2]
        ]
        if len(rows) != 1:
            raise ValueError(
                "Уточните название или выберите задачу в разделе «Память»."
            )
        db.set_task_done(rows[0], done)
        return "Задача выполнена." if done else "Задача снова в списке."

    r(
        "task_change",
        r"(заверши|верни) задачу (.+)",
        finish,
        "Заверши задачу проверить почту",
        2,
    )
    r(
        "calendar",
        "календарь|календари|мои напоминания",
        lambda m: (
            "\n".join(
                datetime.fromtimestamp(t).strftime("%d.%m %H:%M") + "  " + v
                for _, v, t, _ in sorted(db.rows("alarm"), key=lambda item: item[2])
            )
            or "Событий нет."
        ),
        "Календарь",
        remote=False,
    )
