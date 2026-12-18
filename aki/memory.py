"""Explicit memory writes, small talk and user-controlled preferences."""

import random


def install(e):
    db = e.db

    def remember(m):
        db.add("memory", m[1])
        return random.choice(["Запомнил.", "Сохранено.", "Учту."])

    def recall(m):
        return (
            "\n".join(v for _, v, *_ in db.rows("memory"))
            or "Пока нет сохранённых предпочтений."
        )

    def forget(m):
        rows = db.rows("memory")
        if not rows:
            return "Память пуста."
        db.remove("memory", rows[0][0])
        e.chat.clear()
        return "Последняя запись удалена."

    def clear(m):
        db.remove("memory")
        e.chat.clear()
        return "Предпочтения и контекст модели очищены."

    def hello(m):
        owner = db.get("owner", "Палач")
        role = db.get("role")
        return {
            "Серьёзный": "Системы готовы.",
            "Саркастичный": "На связи. Даже процессор не возражает.",
            "Минималистичный": "Слушаю.",
            "Дружелюбный": f"Привет, {owner}! Чем помочь?",
        }.get(role, random.choice([f"Слушаю, {owner}.", f"Я на связи, {owner}."]))

    e.register(
        "read_aloud",
        r"прочитай вслух (.+)",
        lambda m: m[1],
        "Прочитай вслух Доброе утро",
        remote=False,
    )
    e.register(
        "hello",
        "привет|здравствуй|ты здесь|доброе утро|добрый день|добрый вечер",
        hello,
        "Привет",
    )
    e.register(
        "remember",
        r"запомни[, ]+(?:что )?(.+)",
        remember,
        "Запомни, что мой любимый браузер Chrome",
        remote=False,
    )
    e.register(
        "recall",
        r"что ты (?:обо мне помнишь|помнишь обо мне|запомнил)|покажи память",
        recall,
        "Что ты обо мне помнишь?",
        remote=False,
    )
    e.register(
        "forget", r"забудь (?:последнее|эту информацию)", forget, "Забудь последнее", 2
    )
    e.register("clear", "очисти память", clear, "Очисти память", 3)
