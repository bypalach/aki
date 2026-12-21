"""Deterministic Russian intent patterns. No model imports."""

from urllib.parse import quote_plus, urlsplit
import re
from .windows import Desktop, MEDIA, KEYS, ALIASES, APPS
from .hardware import status, detailed
from .core import clean, Clarify

SITES = {
    "ютуб": "https://www.youtube.com/",
    "github": "https://github.com/",
    "гитхаб": "https://github.com/",
    "яндекс": "https://ya.ru/",
    "гугл": "https://google.com/",
    "википедию": "https://ru.wikipedia.org/",
}
YT = r"(?:youtube|ютуб(?:чик|е|а)?|ютюб|ю туб|ютьюб|you tube)"
OPEN = r"(?:открой|запусти|зайди (?:на|в|во)|перейди на|включи|открыть|хочу посмотреть видео на) (?:(?:мне|там|пожалуйста|сайт) )*"
NUM = {
    "ноль": 0,
    "один": 1,
    "одна": 1,
    "одну": 1,
    "две": 2,
    "два": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
    "сто": 100,
}


def number(s):
    if s.isdigit():
        n = int(s)
    elif s in NUM:
        n = NUM[s]
    else:
        a, _, b = s.partition(" ")
        if NUM.get(a, 0) < 20 or NUM[a] % 10 or not 1 <= NUM.get(b, 0) <= 9:
            raise ValueError("Уточните число.")
        n = NUM[a] + NUM[b]
    if not 0 <= n <= 100:
        raise ValueError("Допустимо от 0 до 100.")
    return n


def choices(d):
    return "|".join(map(re.escape, d))


def safe_url(s):
    u = urlsplit(s)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username
        or u.password
        or re.search(r"[\s\\]", s)
    ):
        raise ValueError("Нужна ссылка HTTPS.")
    return s


def install(e, d=None):
    d = d or Desktop(e.db)
    e.desktop = d
    reg = e.register
    reg(
        "status",
        r"состояни[еи] (?:пк|компьютера)|загрузка (?:процессора|цп)|сколько (?:свободной памяти|места на диске)|статус|нагрузка|использование памяти",
        lambda m: status(e.db.root),
        "Состояние компьютера",
    )
    reg(
        "monitor",
        r"покажи процессы|подробная нагрузка|скорость сети|загрузка видеокарты|температура(?: процессора| компонентов| видеокарты)?|место на дисках",
        lambda m: detailed(e.db.root),
        "Покажи процессы",
        remote=False,
    )
    reg("media", choices(MEDIA), lambda m: d.media(MEDIA[m[0]]), "Следующий трек")
    reg(
        "media_title",
        r"что (?:сейчас )?играет|какая (?:сейчас )?песня|название трека",
        lambda m: d.media("title"),
        "Что сейчас играет?",
        remote=False,
    )
    reg("keys", choices(KEYS), lambda m: d.keys(*KEYS[m[0]]), "Открой новую вкладку", 2)
    reg(
        "window",
        r"(?:сверни|разверни|закрой) (?:это |активное )?окно",
        lambda m: d.window(m[0]),
        "Закрой это окно",
        2,
    )
    reg(
        "power",
        r"(?:выключи|перезагрузи|заблокируй) (?:компьютер|пк|ноутбук)|переведи компьютер в спящий режим",
        lambda m: d.power(m[0]),
        "Заблокируй компьютер",
        3,
    )
    pct = r"(\d{1,3}|[а-я]+(?: [а-я]+)??)(?: ?%| процент(?:ов|а)?)?"
    reg(
        "volume",
        r"(?:(?:сделай|поставь|установи|измени) )?(?:громкость|звук) (?:на )?" + pct,
        lambda m: d.volume(number(m[1])),
        "Громкость на 40 процентов",
    )
    reg(
        "sound",
        r"(?:сделай )?(?:по)?(?:тише|громче)|выключи звук|включи звук|без звука",
        lambda m: d.volume(m[0]),
        "Сделай потише",
    )
    reg(
        "brightness",
        r"(?:(?:установи|сделай) )?яркость (?:на )?" + pct,
        lambda m: d.brightness(number(m[1])),
        "Яркость 50%",
        remote=False,
    )

    def go(url, where="browser"):
        result = d.site(url)
        e.context = where
        return result

    reg("youtube", OPEN + YT, lambda m: go(SITES["ютуб"], "youtube"), "Открой YouTube")

    def search(m):
        kind = clean(m[1] or "")
        if re.fullmatch(r"(?:видео )?на " + YT, clean(m[2])):
            raise Clarify("Какое видео найти на YouTube? Назовите тему.")
        if clean(m[2]) in (
            "информацию",
            "информацию о",
            "там",
            "картинки",
            "видео",
            "в интернете",
        ):
            return "Что найти? Назовите тему после слова «найди»."
        if kind == "там" and not e.context:
            raise Clarify("Где искать? Уточните сайт.")
        if not kind and (video := re.fullmatch(r"видео (.+) на " + YT, m[2], re.I)):
            return go(
                "https://www.youtube.com/results?search_query=" + quote_plus(video[1]),
                "youtube",
            )
        q = quote_plus(m[2])
        if kind == "там" and e.context == "яндекс":
            return go("https://yandex.ru/search/?text=" + q, "яндекс")
        if kind == "там" and e.context not in ("youtube", "browser", "гугл"):
            raise Clarify("Для этого сайта поиск не настроен. Назовите площадку.")
        if kind == "там" and e.context == "youtube" or re.search(YT, kind):
            return go("https://www.youtube.com/results?search_query=" + q, "youtube")
        return go(
            "https://www.google.com/search?"
            + ("tbm=isch&" if kind in ("картинки", "изображения") else "")
            + "q="
            + q
        )

    reg(
        "search",
        r"(?:найди|поищи|загугли|ищи) (?:(там|(?:видео )?на "
        + YT
        + r"|картинки|изображения|в интернете|информацию о) )?(.+)",
        search,
        "Найди на ютубе музыку",
    )

    def app(m):
        # Well-formed video requests already matched video_by_date. Do not
        # treat a misheard channel name as an application or a custom site.
        if e.origin == "voice" and re.match(
            r"^(?:последний|последнее|предыдущий|предыдущее|новейший|самый свежий) "
            r"(?:ролик|видео|выпуск) ",
            m[1],
        ):
            raise Clarify(
                "Уточните канал. Например, «Включи последний ролик с канала Наука»."
            )
        name = re.sub(r"^(браузер|блокнот|калькулятор)(?:а|ы|ов|ом)$", r"\1", m[1])
        if name in (
            "любимую программу",
            "любимое приложение",
            "любимый сайт",
            "любимую игру",
        ):
            subject = {
                "любимую программу": "любимая программа",
                "любимую игру": "любимая игра",
            }.get(name, name)
            for _, fact, *_ in e.db.rows("memory"):
                if v := re.fullmatch(
                    "(?:мой |моя |мое )?" + subject + " (.+)", clean(fact)
                ):
                    name = clean(v[1])
                    break
        if name in SITES:
            result = go(SITES[name], name)
            return "Открыл Яндекс." if name == "яндекс" else result
        if name in e.db.get("sites", {}):
            return go(safe_url(e.db.get("sites")[name]), name)
        if name == "браузер":
            for _, fact, *_ in e.db.rows("memory"):
                if v := re.fullmatch("(?:мой )?любимый браузер (.+)", fact.lower()):
                    name = clean(v[1])
                    break
        allowed = e.db.get("apps", {})
        if (
            isinstance(d, Desktop)
            and e.catalog
            and e.direct_request
            and e.origin in ("local", "voice")
            and name not in APPS
            and name != "браузер"
            and name not in allowed
            and ALIASES.get(name) not in allowed
        ):
            res = e.catalog.resolve(name)
        else:
            res = d.app(name)
        e.dialogue.set(e.origin, app=name, site="browser" if m[1] == "браузер" else "")
        return res

    reg("app", OPEN + r"(.{1,90})", app, "Открой браузер")
