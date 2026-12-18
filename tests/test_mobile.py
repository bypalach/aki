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


def delayed_timer(m):
    """An inert first step and a local test DB. No Windows actions."""
    import threading

    engine = m.w.engine
    engine.scenarios.save(
        dict(
            name="Проверка",
            phrases=["тестовая задержка"],
            steps=["который час", "ждать 6", "таймер на пять минут"],
            reply="Готово",
            hotkey="",
            condition="Всегда",
        )
    )
    started = threading.Event()
    wait = engine.wait

    def observe(seconds):
        started.set()
        return wait(seconds)

    engine.wait = observe
    return started


@pytest.mark.parametrize("reason", ["revoke", "logout", "expire", "stop"])
def test_cancel_pending_phone_steps(server, reason):
    from concurrent.futures import ThreadPoolExecutor

    m, pin, post = server
    token = post("pair", pin).json()["token"]
    key = m.sessions.key(token)
    started = delayed_timer(m)
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(post, "command", "тестовая задержка".encode(), token)
        assert started.wait(2)
        if reason == "revoke":
            m.sessions.revoke(key)
        elif reason == "logout":
            assert post("logout", token=token).status_code == 200
        elif reason == "expire":
            with m.sessions.lock:
                m.sessions.devices[key] = ("127.0.0.1", 0)
        else:
            m.stop()
        assert response.result(timeout=2).status_code == 401
    assert not m.w.db.rows("alarm")
    assert "отменено" in m.w.db.rows("event")[0][1]
    assert m.w.engine.run("посчитай 6*7") == "42"


def test_connection_closed_mid_scenario(server):
    """Exercise an actual closed TLS socket, not a mocked ASGI disconnect."""
    import http.client, ssl

    m, pin, post = server
    token = post("pair", pin).json()["token"]
    started = delayed_timer(m)
    context = ssl.create_default_context(cafile=str(m.w.db.root / "phone-cert.pem"))
    conn = http.client.HTTPSConnection(m.host, context=context, timeout=4)
    try:
        conn.request(
            "POST",
            "/command",
            "тестовая задержка".encode(),
            {"Authorization": "Bearer " + token},
        )
        assert started.wait(2)
    finally:
        conn.close()
    assert m.w.engine.cancel.wait(2)
    assert m.w.engine.lock.acquire(timeout=2)
    try:
        assert not m.w.db.rows("alarm")
    finally:
        m.w.engine.lock.release()
    assert post("command", "посчитай 7*6".encode(), token).json()["answer"] == "42"


@pytest.mark.parametrize("same_device", [True, False])
def test_session_boundary_between_commands(server, same_device):
    m, pin, post = server
    first = post("pair", pin).json()["token"]
    second = post("pair", m.sessions.issue()).json()["token"]

    def action(_):
        m.sessions.revoke(m.sessions.key(first if same_device else second))
        return "Тест"

    desktop = m.w.engine.desktop
    desktop.app = Mock(side_effect=action)
    desktop.volume = Mock(return_value="20%")
    result = post("command", "Открой блокнот и сделай громкость 20%".encode(), first)
    desktop.app.assert_called_once_with("блокнот")
    if same_device:
        assert result.status_code == 401
        desktop.volume.assert_not_called()
    else:
        assert result.json()["answer"] == "Тест\n20%"
        desktop.volume.assert_called_once_with(20)


def test_request_cancel_is_scoped_to_device_and_request(server):
    from concurrent.futures import ThreadPoolExecutor

    m, pin, post = server
    token = post("pair", pin).json()["token"]
    other = post("pair", m.sessions.issue()).json()["token"]
    target = {"X-AKI-Request": "a1" * 12}
    expired = {"X-AKI-Request": "c3" * 12}
    started = delayed_timer(m)
    assert post("cancel", token=token, **{"X-AKI-Request": "oops"}).status_code == 400
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(
            post, "command", "тестовая задержка".encode(), token, **target
        )
        assert started.wait(2)
        assert post("cancel", token=other, **target).status_code == 409
        assert post("cancel", token=token, **expired).status_code == 409
        assert post("command", "время".encode(), token).status_code == 409
        assert not response.done()
        assert post("cancel", token=token, **target).status_code == 200
        result = response.result(timeout=2)
        assert result.status_code == 200
        assert result.json()["answer"].endswith("Отменено.")
    assert not m.w.db.rows("alarm")
    assert post("cancel", token=token, **target).status_code == 409
    assert post("command", "посчитай 9*9".encode(), token).json()["answer"] == "81"


def test_cancel_during_decoding(server):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    m, pin, post = server
    token = post("pair", pin).json()["token"]
    target = {"X-AKI-Request": "fe" * 12}
    started, finish = threading.Event(), threading.Event()

    def decode(_):
        started.set()
        assert finish.wait(3)
        return "таймер на пять минут"

    m.decode = decode
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(post, "voice", b"0" * 9000, token, **target)
        try:
            assert started.wait(2)
            assert post("cancel", token=token, **target).status_code == 200
        finally:
            finish.set()
        assert response.result(timeout=2).json()["answer"] == "Отменено."
    assert not m.w.db.rows("alarm")
