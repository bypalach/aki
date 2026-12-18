"""Local planner, bounded arithmetic and unit conversion."""

import ast, operator, random, time, math, re
from datetime import datetime, timedelta
from .basic import number
from .hardware import MODES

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


def convert(m):
    n = float(m[1].replace(",", "."))
    for group in UNITS:
        if m[2] in group and m[3] in group:
            return f"{n * group[m[2]] / group[m[3]]:g} {m[3]}"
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
        return (
            "Напомню " + datetime.fromtimestamp(due).strftime("%d.%m %H:%M:%S") + "."
        )

    def timer(m):
        n = int(m[1]) if m[1].isdigit() else number(m[1])
        scale = {"с": 1, "м": 60, "ч": 3600}[m[2][0]]
        if n < 1 or n * scale > 31536000:
            raise ValueError("Интервал от секунды до года.")
        return alarm(time.time() + n * scale, m[3] or "Таймер завершён.")

    def clock(m):
        now = datetime.now()
        due = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        return alarm(due.timestamp(), "Будильник")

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
        r"(?:сколько будет|посчитай|вычисли) (.+)",
        lambda m: calculate(m[1]),
        "Посчитай (2 + 3) * 4",
    )
    r(
        "convert",
        r"(?:переведи|конвертируй) (\d+(?:[.,]\d+)?) ([а-я]+) в ([а-я]+)",
        convert,
        "Переведи 5 км в м",
    )
    r(
        "random",
        r"(?:назови )?случайное число(?: от (\d{1,9}) до (\d{1,9}))?",
        lambda m: str(random.randint(int(m[1] or 1), int(m[2] or 100))),
        "Случайное число от 1 до 10",
    )
    r(
        "timer",
        r"(?:(?:поставь|запусти|установи) )?(?:таймер(?: на)?|напомни через) (\d{1,7}|[а-я]+(?: [а-я]+)??) (секунд[уы]?|минут[уы]?|час(?:а|ов)?)(?: (.+))?",
        timer,
        "Напомни через 10 минут сделать перерыв",
    )
    r(
        "alarm",
        r"(?:(?:поставь|установи) )?будильник на (\d\d?)[: ](\d\d)",
        clock,
        "Будильник на 07:30",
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
        "calendar",
        "календарь|мои напоминания",
        lambda m: (
            "\n".join(
                datetime.fromtimestamp(t).strftime("%d.%m %H:%M") + "  " + v
                for _, v, t, _ in reversed(db.rows("alarm"))
            )
            or "Событий нет."
        ),
        "Календарь",
        remote=False,
    )
