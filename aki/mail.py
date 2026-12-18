"""Optional single-recipient plain-text SMTP. The exact envelope is approved on the PC."""

from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import json
import re
import smtplib
import ssl
import unicodedata

from .core import clean
from .storage import SECRET

LABEL = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
DOMAIN = rf"(?:{LABEL}\.)+[a-zA-Z]{{2,63}}"
ADDRESS = rf"[A-Za-z0-9_+-]+(?:\.[A-Za-z0-9_+-]+)*@{DOMAIN}"


def address(text):
    if (
        not isinstance(text, str)
        or len(text) > 254
        or len(text.split("@")[0]) > 64
        or not re.fullmatch(ADDRESS, text)
    ):
        raise ValueError("Нужен один почтовый адрес без имени и пробелов.")
    return text


def contacts(text):
    result = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, _, recipient = line.partition("=")
        label = clean(key)
        if not re.fullmatch(r"[a-zа-я-]{1,32}", label) or label in result:
            raise ValueError("Нужны разные псевдонимы из одного слова.")
        result[label] = address(recipient.strip())
    if not 1 <= len(result) <= 20:
        raise ValueError("Добавьте от одного до двадцати получателей.")
    return result


def settings(host, sender, password, people):
    if not isinstance(host, str) or not re.fullmatch(DOMAIN, host) or len(host) > 253:
        raise ValueError("Укажите имя SMTP-сервера, без ссылки и номера порта.")
    if (
        not isinstance(password, str)
        or not 1 <= len(password) <= 256
        or not password.isascii()
        or not password.isprintable()
    ):
        raise ValueError("Нужен пароль приложения для SMTP.")
    return dict(
        host=host, sender=address(sender), password=password, people=contacts(people)
    )


def seal(data):
    import win32crypt

    return win32crypt.CryptProtectData(data, "AKI mail", None, None, None, 1)


def unseal(data):
    import win32crypt

    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]


def save(root, data):
    file = root / "mail.dpapi"
    temp = file.with_suffix(".tmp")
    try:
        payload = seal(json.dumps(data, ensure_ascii=False).encode())
        temp.write_bytes(payload)
        temp.replace(file)
    except Exception as exc:
        raise ValueError(
            "Не удалось защитить данные почты через Windows DPAPI."
        ) from exc
    finally:
        temp.unlink(missing_ok=True)


def lines(people):
    return "\n".join(f"{alias} = {email}" for alias, email in people.items())


def load(root):
    path = root / "mail.dpapi"
    if not path.exists():
        raise ValueError("Сначала настройте почту в разделе «Голосовые команды».")
    try:
        if path.stat().st_size > 65536:
            raise ValueError()
        data = json.loads(unseal(path.read_bytes()))
        return settings(
            data["host"], data["sender"], data["password"], lines(data["people"])
        )
    except Exception as exc:
        raise ValueError(
            "Не удалось открыть настройки почты. Сохраните их заново."
        ) from exc


@dataclass(frozen=True)
class Letter:
    host: str
    sender: str
    password: str = field(repr=False)
    recipient: str
    body: str = field(repr=False)


def prepare(root, match):
    name, _, body = (match[1] or "").partition(" ")
    body = body.strip()
    if (
        not body
        or len(body) > 500
        or SECRET.search(body)
        or any(unicodedata.category(c) in ("Cf", "Cc", "Cs") for c in body)
    ):
        raise ValueError("Назовите получателя и текст письма до 500 символов.")
    data = load(root)
    recipient = data["people"].get(clean(name.rstrip(":")))
    if not recipient:
        raise ValueError("Такого псевдонима нет среди получателей.")
    letter = Letter(data["host"], data["sender"], data["password"], recipient, body)
    preview = (
        f"Электронное письмо через {letter.host}\nОт • {letter.sender}\n"
        f"Кому • {letter.recipient}\nТема • Сообщение от AKI\n\n{letter.body}"
    )
    return preview, letter


def deliver(letter):
    message = EmailMessage()
    message["From"] = letter.sender
    message["To"] = letter.recipient
    message["Subject"] = "Сообщение от AKI"
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=letter.sender.split("@", 1)[1])
    message.set_content(letter.body, charset="utf-8", cte="base64")
    accepted = False
    try:
        with smtplib.SMTP_SSL(
            letter.host, 465, timeout=12, context=ssl.create_default_context()
        ) as client:
            client.login(letter.sender, letter.password)
            failed = client.send_message(
                message, from_addr=letter.sender, to_addrs=[letter.recipient]
            )
            accepted = not failed
    except smtplib.SMTPAuthenticationError:
        raise ValueError(
            "Сервер не принял данные для входа. Проверьте пароль приложения."
        ) from None
    except smtplib.SMTPRecipientsRefused:
        raise ValueError("Сервер отклонил адрес получателя.") from None
    except (OSError, smtplib.SMTPException, ValueError):
        # QUIT can fail after the SMTP server accepted DATA. Do not retry delivery.
        pass
    if not accepted:
        raise ValueError(
            "Нет подтверждения от почтового сервера. Перед повтором проверьте отправку."
        )
    return "Почтовый сервер принял письмо."


def install(engine):
    engine.register(
        "send_mail",
        r"(?:отправь|пошли) (?:письмо|сообщение)(?: (.+))?",
        deliver,
        "Отправь письмо себе Напомни о встрече",
        level=2,
        remote=False,
        prepare=lambda match: prepare(engine.db.root, match),
    )


def configure(window):
    from PySide6.QtWidgets import (
        QDialog,
        QLineEdit,
        QPlainTextEdit,
        QVBoxLayout,
        QMessageBox,
    )
    from .ui import label, row, button

    root = window.db.root
    path = root / "mail.dpapi"
    old = {}
    error = ""
    if path.exists():
        try:
            old = load(root)
        except ValueError as exc:
            error = str(exc)
    dialog = QDialog(window)
    dialog.setWindowTitle("Письма по подтверждению")
    dialog.setMinimumWidth(440)
    layout = QVBoxLayout(dialog)
    layout.addWidget(label("SMTP ЧЕРЕЗ TLS   •   ПОРТ 465", "tag"))
    layout.addWidget(
        label(
            "Отправка только на указанные адреса после просмотра письма на ПК. Настройки защищает Windows DPAPI.",
            "muted",
            True,
        )
    )
    host = QLineEdit(old.get("host", ""))
    sender = QLineEdit(old.get("sender", ""))
    password = QLineEdit()
    password.setEchoMode(QLineEdit.Password)
    password.setMaxLength(256)
    for widget, title, example in (
        (host, "Сервер", "smtp.example.org"),
        (sender, "Ваш адрес", "me@example.org"),
        (
            password,
            "Пароль приложения",
            "Оставьте пустым, чтобы сохранить прежний"
            if old
            else "Отдельный пароль для SMTP",
        ),
    ):
        widget.setPlaceholderText(example)
        widget.setAccessibleName(title)
        layout.addWidget(label(title))
        layout.addWidget(widget)
    layout.addWidget(label("Получатели • один псевдоним и адрес в каждой строке"))
    people = QPlainTextEdit(lines(old.get("people", {})))
    people.setPlaceholderText("себе = me@example.org")
    people.setMaximumHeight(105)
    layout.addWidget(people)
    warning = label(error, "tag", True)
    layout.addWidget(warning)

    def apply():
        secret = password.text()
        if host.text().strip() == old.get("host") and sender.text().strip() == old.get(
            "sender"
        ):
            secret = secret or old.get("password", "")
        try:
            data = settings(
                host.text().strip(), sender.text().strip(), secret, people.toPlainText()
            )
            save(root, data)
        except (ValueError, OSError) as exc:
            warning.setText(str(exc))
            return
        dialog.accept()

    def remove():
        if (
            QMessageBox.question(
                dialog,
                "Почта",
                "Удалить настройки почты и адреса?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                warning.setText("Не удалось удалить файл настроек.")
                return
            dialog.accept()

    erase = button("Удалить", remove)
    erase.setEnabled(path.exists())
    layout.addWidget(
        row(
            erase,
            None,
            button("Отмена", dialog.reject),
            button("Сохранить", apply, "action"),
        )
    )
    dialog.exec()
    password.clear()
    old.clear()
    dialog.deleteLater()
