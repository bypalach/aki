import socket, requests
from types import SimpleNamespace
from aki.mobile import Mobile, private
from aki.assistant import create
from aki.storage import Store
from unittest.mock import Mock
import pytest


@pytest.fixture
def server(tmp_path):
    engine = create(Store(tmp_path))
    m = Mobile(
        SimpleNamespace(
            engine=engine,
            db=engine.db,
            scenarios=engine.scenarios,
            bus=Mock(),
            refresh=Mock(),
        )
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    pin = m.start("127.0.0.1", port)
    session = requests.Session()
    session.trust_env = False
    session.verify = str(tmp_path / "phone-cert.pem")

    def post(op, data="", token=None, **headers):
        if token:
            headers["Authorization"] = "Bearer " + token
        return session.post(m.url + "/" + op, data=data, headers=headers, timeout=4)

    try:
        yield m, pin, post
    finally:
        session.close()
        m.stop()
        m.thread.join(4)
        assert not m.thread.is_alive()


def test_pair(server):
    m, pin, post = server
    assert post("status").status_code == 401
    assert post("pair", pin, Origin="https://other.example").status_code == 403
    token = post("pair", pin).json()["token"]
    assert post("pair", pin).status_code == 401
    assert ":" in post("command", "время".encode(), token).json()["answer"]
    assert (
        "Недоступно"
        in post("command", "выключи компьютер".encode(), token).json()["answer"]
    )
    assert "ЦП" in post("status", token=token).json()["answer"]
    assert post("voice", b"1" * 513000, token).status_code == 413
    m.sessions.revoke(m.sessions.key(token))
    assert post("status", token=token).status_code == 401


def test_rate(server):
    m, pin, post = server
    for _ in range(5):
        assert post("pair", "bad").status_code == 401
    assert post("pair", pin).status_code == 429


def test_lan():
    assert not private("0.0.0.0") and not private("8.8.8.8") and private("192.168.0.42")


def test_one_use_code_and_expiry(server):
    m, pin, post = server
    assert 0 < m.sessions.remaining() <= 180
    token = post("pair", pin).json()["token"]
    assert m.sessions.remaining() == 0
    k = m.sessions.key(token)
    m.sessions.devices[k] = ("127.0.0.1", 0)
    assert post("status", token=token).status_code == 401
    assert not m.sessions.current()


def test_revocation_during_voice(server):
    m, pin, post = server
    token = post("pair", pin).json()["token"]
    m.voice_slot.acquire()
    assert post("voice", b"0" * 9000, token).status_code == 409
    m.voice_slot.release()

    def decode(_):
        m.sessions.revoke()
        return "Поставь таймер на пять минут"

    m.decode = decode
    assert post("voice", b"0" * 9000, token).status_code == 401
    assert not m.w.db.rows("alarm")
