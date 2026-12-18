"""Mail tests never contact an external server or any actual recipient."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email import policy
from email.parser import BytesParser
import socket
import ssl
from unittest.mock import Mock, MagicMock

import pytest

from aki import mail
from aki.mobile import tls
from aki.assistant import create
from aki.storage import Store


def example():
    return mail.settings(
        "smtp.example.invalid",
        "owner@example.invalid",
        "test-only",
        "себе = inbox@example.invalid",
    )


@pytest.fixture
def configured(tmp_path, monkeypatch):
    with closing(Store(tmp_path)) as db:
        monkeypatch.setattr(mail, "load", lambda _: example())
        yield create(db, desktop=Mock())


def test_confirmation_precedes_network(configured, monkeypatch):
    network = Mock(side_effect=AssertionError())
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", network)
    e = configured
    e.confirm = Mock(return_value=False)
    for source in ["voice", "local"]:
        assert (
            e.run("Аки, отправь письмо себе Привет, Палач! И открой браузер", source)
            == "Отменено."
        )
        level, description = e.confirm.call_args.args
        assert level == 2 and "Кому • inbox@example.invalid" in description
        assert (
            "Привет, Палач! И открой браузер" in description
            and "test-only" not in description
        )
    for source in ["model", "phone"]:
        assert "Недоступно" in e.run("отправь сообщение себе Тест", source)
    assert e.confirm.call_count == 2
    assert "нет среди" in e.run("Отправь письмо другу Встречаемся в парке")
    assert "секрет" in e.run("Отправь письмо себе пароль от сервиса")
    assert "500" in e.run("Отправь письмо себе Привет" + "!" * 505 + " конец")
    assert not e.chat.history and not e.desktop.mock_calls
    assert all("Привет" not in r[1] and "@" not in r[1] for r in e.db.rows("event"))
    network.assert_not_called()


@pytest.mark.parametrize(
    "line",
    [
        "имя = a@example.invalid, b@example.invalid",
        "имя = a@example.invalid\nимя = b@example.invalid",
        "x = a@b.invalid\nBcc: x@z.invalid",
        "два слова = x@z.invalid",
        "",
        "x = abc",
    ],
)
def test_fixed_addresses(line):
    with pytest.raises(ValueError):
        mail.contacts(line)


def test_mail_save_is_sealed(tmp_path, monkeypatch):
    data = example()
    # The Windows variant exercises DPAPI itself in a temporary directory.
    import os

    if os.name != "nt":
        monkeypatch.setattr(mail, "seal", lambda b: b[::-1])
        monkeypatch.setattr(mail, "unseal", lambda b: b[::-1])
    mail.save(tmp_path, data)
    assert mail.load(tmp_path) == data
    p = tmp_path / "mail.dpapi"
    assert b"test-only" not in p.read_bytes()
    assert not (tmp_path / "mail.tmp").exists()
    p.write_bytes(b"damaged")
    with pytest.raises(ValueError, match="настройки"):
        mail.load(tmp_path)


def test_unconfirmed_delivery_is_never_retried(configured, monkeypatch):
    network = MagicMock()
    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", network)
    conn = network.return_value.__enter__.return_value
    conn.send_message.side_effect = TimeoutError("test-only")
    configured.confirm = lambda *_: True
    res = configured.run("отправь письмо себе Привет")
    assert "Нет подтверждения" in res and "test-only" not in res
    assert network.call_count == conn.send_message.call_count == 1


def test_real_smtp_local_only(tmp_path, configured, monkeypatch):
    """Use a temporary listener on loopback, no relay, no delivery or DNS."""
    params, _ = tls(tmp_path, "127.0.0.1")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(
        params["ssl_certfile"], params["ssl_keyfile"], params["ssl_keyfile_password"]
    )
    smtp = mail.smtplib.SMTP_SSL

    def receive(listener):
        conn, _ = listener.accept()
        conn.settimeout(6)
        with (
            ctx.wrap_socket(conn, server_side=True) as connected,
            connected.makefile("rb") as f,
        ):
            connected.sendall(b"220 localhost\r\n")
            assert f.readline().lower().startswith(b"ehlo")
            connected.sendall(b"250-localhost\r\n250 AUTH PLAIN\r\n")
            assert f.readline().startswith(b"AUTH PLAIN ")
            connected.sendall(b"235 OK\r\n")
            assert f.readline().lower().startswith(b"mail from:<owner@example.invalid>")
            connected.sendall(b"250 OK\r\n")
            assert f.readline().lower().startswith(b"rcpt to:<inbox@example.invalid>")
            connected.sendall(b"250 OK\r\n")
            assert f.readline().lower().strip() == b"data"
            connected.sendall(b"354 continue\r\n")
            parts = []
            while line := f.readline():
                if line == b".\r\n":
                    break
                parts.append(line)
            connected.sendall(b"250 OK\r\n")
            assert f.readline().lower().strip() == b"quit"
            connected.sendall(b"221 bye\r\n")
            return BytesParser(policy=policy.default).parsebytes(b"".join(parts))

    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(8)
        listener.listen(1)

        def local(host, port, timeout, context):
            assert (host, port) == ("smtp.example.invalid", 465)
            assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
            context.load_verify_locations(params["ssl_certfile"])
            return smtp(
                "127.0.0.1",
                listener.getsockname()[1],
                timeout=timeout,
                context=context,
                local_hostname="localhost",
            )

        monkeypatch.setattr(mail.smtplib, "SMTP_SSL", local)
        server = worker.submit(receive, listener)
        configured.confirm = lambda level, text: level == 2 and "Скоро встреча!" in text
        assert (
            configured.run("Отправь письмо себе Скоро встреча!")
            == "Почтовый сервер принял письмо."
        )
        msg = server.result(timeout=9)
    assert (
        msg["To"] == "inbox@example.invalid"
        and msg.get_content().strip() == "Скоро встреча!"
    )
    assert not msg.is_multipart() and not configured.desktop.mock_calls
