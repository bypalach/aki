"""Text normalization for Silero v4, which expects numbers written as words."""

import re

ONES = "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
TENS = [
    "",
    "",
    "двадцать",
    "тридцать",
    "сорок",
    "пятьдесят",
    "шестьдесят",
    "семьдесят",
    "восемьдесят",
    "девяносто",
]
HUNDREDS = [
    "",
    "сто",
    "двести",
    "триста",
    "четыреста",
    "пятьсот",
    "шестьсот",
    "семьсот",
    "восемьсот",
    "девятьсот",
]


def noun(n, forms):
    return forms[
        2 if 11 <= n % 100 <= 14 else 0 if n % 10 == 1 else 1 if 2 <= n % 10 <= 4 else 2
    ]


def words(n, feminine=False):
    if n < 20:
        return {1: "одна", 2: "две"}.get(n, ONES[n]) if feminine else ONES[n]
    if n < 100:
        return TENS[n // 10] + (" " + words(n % 10, feminine) if n % 10 else "")
    if n < 1000:
        return HUNDREDS[n // 100] + (" " + words(n % 100, feminine) if n % 100 else "")
    for k, forms in (
        (10**9, ("миллиард", "миллиарда", "миллиардов")),
        (10**6, ("миллион", "миллиона", "миллионов")),
        (1000, ("тысяча", "тысячи", "тысяч")),
    ):
        if n >= k:
            q, r = divmod(n, k)
            return (
                words(q, k == 1000)
                + " "
                + noun(q, forms)
                + (" " + words(r, feminine) if r else "")
            )


def spoken(text):
    def clock(m):
        h, n = map(int, m.groups())
        return (
            words(h)
            + " "
            + noun(h, ("час", "часа", "часов"))
            + " "
            + words(n, True)
            + " "
            + noun(n, ("минута", "минуты", "минут"))
        )

    text = re.sub(r"https?://\S+", "ссылка в диалоге", text)
    text = re.sub(r"\b(\d{1,2}):(\d\d)\b", clock, text)
    text = re.sub(
        r"(\d{1,3})%",
        lambda m: (
            words(int(m[1]))
            + " "
            + noun(int(m[1]), ("процент", "процента", "процентов"))
        ),
        text,
    )
    text = re.sub(
        r"\d+",
        lambda m: (
            words(int(m[0]))
            if len(m[0]) <= 12
            else " ".join(ONES[int(v)] for v in m[0])
        ),
        text,
    )
    for k, v in [
        ("YouTube", "ютуб"),
        ("Discord", "дискорд"),
        ("AKI", "Аки"),
        ("ГБ", "гигабайт"),
        ("ОЗУ", "оперативная память"),
        ("ЦП", "процессор"),
        ("°C", "градусов"),
    ]:
        text = text.replace(k, v)
    return " ".join(text.split())
