"""Explicit online lookups. Results never return to the command parser."""

import requests
from defusedxml import ElementTree


def fetch(url, params=None):
    r = requests.get(
        url,
        params=params,
        headers={"User-Agent": "AKI-Desktop/0.1 (personal assistant; local use)"},
        timeout=(5, 12),
    )
    r.raise_for_status()
    return r


def city_from_phrase(value, default):
    words = (value or "").replace("сегодня", " ").replace("завтра", " ").split()
    if words and words[0] == "в":
        words = words[1:]
    raw = " ".join(words)
    if not raw:
        return default
    return {
        "москве": "Москва",
        "питере": "Санкт-Петербург",
        "санкт петербурге": "Санкт-Петербург",
        "санкт-петербурге": "Санкт-Петербург",
        "екатеринбурге": "Екатеринбург",
        "сочи": "Сочи",
        "казани": "Казань",
        "новосибирске": "Новосибирск",
        "краснодаре": "Краснодар",
        "минске": "Минск",
        "красноярске": "Красноярск",
        "астане": "Астана",
    }.get(raw, raw)


def weather(city):
    results = (
        fetch(
            "https://geocoding-api.open-meteo.com/v1/search",
            dict(name=city, count=1, language="ru"),
        )
        .json()
        .get("results")
    )
    if not results:
        raise ValueError("Уточните город в именительном падеже.")
    loc = results[0]
    data = fetch(
        "https://api.open-meteo.com/v1/forecast",
        dict(
            latitude=loc["latitude"],
            longitude=loc["longitude"],
            current="temperature_2m,wind_speed_10m",
            daily="temperature_2m_max,temperature_2m_min",
            forecast_days=2,
            timezone="auto",
        ),
    ).json()
    c, d = data["current"], data["daily"]
    return f"{loc['name']} • {c['temperature_2m']} °C, ветер {c['wind_speed_10m']} км/ч. Завтра от {d['temperature_2m_min'][1]} до {d['temperature_2m_max'][1]} °C.\nhttps://open-meteo.com/"


def wiki(query, summary=None):
    pages = (
        fetch(
            "https://ru.wikipedia.org/w/api.php",
            dict(
                action="query",
                generator="search",
                gsrsearch=query,
                gsrlimit=3,
                prop="extracts",
                exintro=1,
                explaintext=1,
                format="json",
                formatversion=2,
            ),
        )
        .json()
        .get("query", {})
        .get("pages", [])
    )
    if not pages:
        return "Ничего не найдено."
    pages = sorted(pages, key=lambda p: p.get("index", 99))
    sources = "\n".join(
        f"{p['title']} • https://ru.wikipedia.org/?curid={int(p['pageid'])}"
        for p in pages
    )
    body = "\n".join(p.get("extract", "")[:800] for p in pages)
    return (summary(body) if summary else body[:900]) + "\n" + sources


def news():
    rss = fetch("https://feeds.bbci.co.uk/russian/rss.xml")
    items = ElementTree.fromstring(rss.content).findall("./channel/item")
    return (
        "\n".join(
            i.findtext("title", "") + "\n" + i.findtext("link", "") for i in items[:5]
        )
        or "В ленте нет новостей."
    )


def install(e):
    e.register(
        "weather",
        r"(?:покажи |какая |скажи )?(?:(?:сегодня|завтра) )?(?:погод[ау]|прогноз погоды)(?: (.+))?",
        lambda m: weather(city_from_phrase(m[1], e.db.get("city", "Москва"))),
        "Погода Москва",
    )
    e.register(
        "wiki",
        r"(?:определение слова|справка|найди сведения о) (.+)",
        lambda m: wiki(m[1]),
        "Справка инерция",
    )
    e.register(
        "digest",
        r"кратко найди (.+)",
        lambda m: wiki(m[1], e.ai.summarize),
        "Кратко найди квантовая физика",
        remote=False,
    )
    e.register(
        "news",
        "(?:расскажи |покажи )?(?:последние )?новости",
        lambda m: news(),
        "Последние новости",
    )
