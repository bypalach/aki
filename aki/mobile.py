"""Optional LAN-only HTTPS service. Pairing codes and sessions live in RAM."""

import asyncio, re, hashlib, ipaddress, secrets, socket, threading, time
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import defaultdict, deque
import numpy as np
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from .hardware import status

LAN = [
    ipaddress.ip_network(x)
    for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
]


def private(s):
    try:
        return any(ipaddress.ip_address(s) in net for net in LAN)
    except ValueError:
        return False


def addresses():
    import psutil

    return list(
        dict.fromkeys(
            a.address
            for items in psutil.net_if_addrs().values()
            for a in items
            if a.family == socket.AF_INET
            and private(a.address)
            and not a.address.startswith("127.")
        )
    )


def tls(root, ip):
    if not private(ip):
        raise ValueError("Нужен локальный IPv4.")
    trusted = root / "tls"
    certfile, keyfile = trusted / "fullchain.pem", trusted / "key.pem"
    if certfile.exists() or keyfile.exists():
        if not keyfile.exists() or not certfile.exists():
            raise ValueError("Нужны оба файла tls/fullchain.pem и tls/key.pem.")
        cert = x509.load_pem_x509_certificate(certfile.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if ipaddress.ip_address(ip) not in san.get_values_for_type(x509.IPAddress):
            raise ValueError("IP отсутствует в SAN сертификата.")
        if (
            not cert.not_valid_before_utc
            <= datetime.now(timezone.utc)
            < cert.not_valid_after_utc
        ):
            raise ValueError("Сертификат недействителен.")
        return dict(
            ssl_keyfile=str(keyfile), ssl_certfile=str(certfile)
        ), cert.fingerprint(hashes.SHA256()).hex(":")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "AKI local")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=90))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]),
            False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), False
        )
        .sign(key, hashes.SHA256())
    )
    keyfile = root / "phone-key.pem"
    certfile = root / "phone-cert.pem"
    password = secrets.token_urlsafe(32)
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(password.encode()),
        )
    )
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return dict(
        ssl_keyfile=str(keyfile),
        ssl_certfile=str(certfile),
        ssl_keyfile_password=password,
    ), cert.fingerprint(hashes.SHA256()).hex(":")


class Sessions:
    def __init__(self):
        self.lock = threading.RLock()
        self.devices = {}
        self.calls = defaultdict(deque)
        self.pin = ""
        self.until = 0

    def issue(self):
        with self.lock:
            self.pin = f"{secrets.randbelow(100000000):08d}"
            self.until = time.monotonic() + 180
            return self.pin

    def remaining(self):
        with self.lock:
            return max(0, int(self.until - time.monotonic() + 0.999)) if self.pin else 0

    def limit(self, key, n):
        with self.lock:
            now = time.monotonic()
            q = self.calls[key]
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= n:
                raise HTTPException(429, "Повторите через минуту.")
            q.append(now)

    def pair(self, ip, pin):
        self.limit("pair", 12)
        self.limit("pair:" + ip, 5)
        with self.lock:
            if (
                not self.pin
                or time.monotonic() > self.until
                or not secrets.compare_digest(self.pin, pin)
            ):
                raise HTTPException(401, "Неверный или истёкший код.")
            self.pin = ""
            token = secrets.token_urlsafe(32)
            self.devices[self.key(token)] = (ip, time.monotonic() + 43200)
            return token

    def key(self, s):
        return hashlib.sha256(s.encode()).hexdigest()

    def check(self, auth):
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "Сопрягите устройство.")
        key = self.key(auth[7:])
        if not self.active(key):
            raise HTTPException(401, "Сеанс завершён.")
        return key

    def active(self, key):
        with self.lock:
            if self.devices.get(key, ("", 0))[1] <= time.monotonic():
                self.devices.pop(key, None)
                return False
            return True

    def revoke(self, key=None):
        with self.lock:
            if key:
                self.devices.pop(key, None)
            else:
                self.devices.clear()
                self.pin = ""

    def current(self):
        with self.lock:
            return [
                (k, ip) for k, (ip, t) in self.devices.items() if t > time.monotonic()
            ]


async def body(req, limit):
    data = bytearray()
    async for block in req.stream():
        if len(data) + len(block) > limit:
            raise HTTPException(413, "Слишком большой запрос.")
        data.extend(block)
    return bytes(data)


def app_for(owner):
    sessions = owner.sessions
    # Only this event loop owns the registry. Workers see just their stop event.
    pending = {}
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security(req, call_next):
        from starlette.responses import PlainTextResponse

        if (
            not private(req.client.host)
            or req.headers.get("host") != owner.host
            or req.headers.get("origin", owner.url) != owner.url
        ):
            return PlainTextResponse("Доступ запрещён", 403)
        response = await call_next(req)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'",
            }
        )
        return response

    @app.get("/")
    def page():
        return HTMLResponse(
            Path(__file__).with_name("phone.html").read_text(encoding="utf-8")
        )

    @app.post("/pair")
    async def pair(req: Request):
        pin = (await body(req, 12)).decode("ascii", "replace")
        if not pin.isascii():
            raise HTTPException(400)
        return {"token": sessions.pair(req.client.host, pin)}

    async def decode(data, auth):
        if len(data) < 8000 or len(data) % 2:
            raise HTTPException(400, "Нужна речь PCM16.")
        if not owner.voice_slot.acquire(blocking=False):
            raise HTTPException(409, "Обработка голоса уже идёт.")
        try:
            sessions.check(auth)
            return await run_in_threadpool(owner.decode, data)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, "Повторите фразу и проверьте голосовой профиль.")
        finally:
            owner.voice_slot.release()

    async def watch_connection(req, stop):
        # Read the ASGI disconnect only after the whole POST body was consumed.
        while True:
            event = await req.receive()
            if event["type"] == "http.disconnect":
                stop.set()
                return

    @app.post("/{op}")
    async def invoke(op: str, req: Request):
        auth = req.headers.get("authorization", "")
        key = sessions.check(auth)
        if op == "logout":
            sessions.revoke(key)
            return {"answer": "Сеанс завершён."}
        request_id = req.headers.get("x-aki-request", "")
        if request_id and not re.fullmatch("[0-9a-f]{24}", request_id):
            raise HTTPException(400)
        if op == "cancel":
            sessions.limit("cancel:" + key, 45)
            # Never let an old response or another device stop the next command.
            current = pending.get(key)
            if request_id and current and current[0] == request_id:
                current[1].set()
                return {"answer": "Остановка запрошена."}
            raise HTTPException(409, "Нет такой активной команды.")
        sessions.limit(key, 45)
        if op == "status":
            status_data = await run_in_threadpool(owner.overview)
            sessions.check(auth)
            return status_data
        if op not in ("voice", "command"):
            raise HTTPException(404)
        if key in pending:
            raise HTTPException(409, "Дождитесь завершения команды.")
        stop = threading.Event()
        pending[key] = request_id, stop
        watcher = None
        try:
            data = await body(req, 16000 * 2 * 16 if op == "voice" else 1024)
            sessions.check(auth)
            if stop.is_set():
                return {"answer": "Отменено."}
            watcher = asyncio.create_task(watch_connection(req, stop))
            if op == "voice":
                cmd = await decode(data, auth)
            else:
                try:
                    cmd = data.decode("utf-8")
                except UnicodeError:
                    raise HTTPException(400)
            sessions.check(auth)
            if stop.is_set():
                return {"answer": "Отменено."}
            if not cmd:
                raise HTTPException(400, "Нет команды.")
            answer = await run_in_threadpool(owner.execute, cmd, auth, stop)
            return {"answer": answer}
        finally:
            stop.set()
            pending.pop(key, None)
            if watcher:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher

    return app


class Mobile:
    def __init__(self, w):
        self.w = w
        self.sessions = Sessions()
        self.server = None
        self.cancel = threading.Event()
        self.thread = None
        self.notifications = deque(maxlen=10)
        self.voice_slot = threading.Lock()

    def overview(self):
        return dict(
            answer=status(self.w.db.root),
            programs=list(self.w.db.get("apps", {})),
            scenarios=[v["phrases"][0] for v in self.w.scenarios.all().values()],
            notifications=list(self.notifications),
        )

    def execute(self, cmd, auth, stop=None):
        engine = self.w.engine
        if not engine.lock.acquire(blocking=False):
            raise HTTPException(409, "AKI занят.")
        try:
            key = self.sessions.check(auth)

            def permitted():
                return (stop is None or not stop.is_set()) and self.sessions.active(key)

            answer = engine.run(cmd, "phone", permit=permitted)
            self.w.bus.post.emit(self.w.refresh)
            if hasattr(self.w.bus, "event"):
                self.w.bus.event.emit("state", "Ожидание")
            self.sessions.check(auth)
            return answer
        finally:
            engine.lock.release()

    def decode(self, data):
        x = np.frombuffer(data, dtype="<i2").astype("f") / 32768
        return self.w.profile.authorize(
            self.w.voice.rec.decode(x), True, self.w.engine.sleeping
        )

    def start(self, ip, port=8743):
        import uvicorn

        if self.thread and self.thread.is_alive():
            raise ValueError("Панель уже запущена.")
        self.cancel.clear()
        self.host = f"{ip}:{port}"
        self.url = "https://" + self.host
        opts, self.fingerprint = tls(self.w.db.root, ip)
        config = uvicorn.Config(
            app_for(self),
            host=ip,
            port=port,
            access_log=False,
            log_config=None,
            proxy_headers=False,
            limit_concurrency=12,
            timeout_keep_alive=4,
            ws="none",
            **opts,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        for _ in range(80):
            if self.cancel.is_set():
                break
            if self.server.started:
                return self.sessions.issue()
            if not self.thread.is_alive():
                break
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("Панель не запущена. Проверьте адрес и порт.")

    def stop(self):
        self.cancel.set()
        self.sessions.revoke()
        if self.server:
            self.server.should_exit = True


def panel(w):
    from .ui import row, label, button
    from PySide6.QtWidgets import QComboBox, QListWidget
    from PySide6.QtGui import QPixmap
    from PySide6.QtCore import Qt
    import qrcode, io

    w.mobile = service = Mobile(w)
    l = w.pages[8]
    ips = QComboBox()
    ips.addItems(addresses())
    qr = label()
    details = label(
        "Панель выключена. Используйте только доверенную домашнюю сеть.", "muted", True
    )
    code = label("", "title")
    sessions = QListWidget()

    def refresh():
        active = service.sessions.current()
        if [sessions.item(i).data(Qt.UserRole) for i in range(sessions.count())] == [
            key for key, _ in active
        ]:
            return
        sessions.clear()
        for key, ip in active:
            sessions.addItem(ip + "   •   " + key[:8])
            sessions.item(sessions.count() - 1).setData(Qt.UserRole, key)

    def heartbeat():
        if not renew.isEnabled():
            return
        if not service.thread or not service.thread.is_alive():
            disable()
            w.error("Панель остановлена. Проверьте подключение к сети.")
            return
        seconds = service.sessions.remaining()
        if seconds:
            code.setText(
                f"Код   {service.sessions.pin}   •   {seconds // 60}:{seconds % 60:02}"
            )
        else:
            code.setText("Код использован или истёк")
        refresh()

    w.phone_heartbeat = heartbeat

    def revoke():
        if item := sessions.currentItem():
            service.sessions.revoke(item.data(Qt.UserRole))
            refresh()

    def issued(pin):
        if service.cancel.is_set():
            return
        code.setText("Код   " + pin + "   •   3:00")
        details.setText(
            service.url
            + "\nСверьте SHA-256 сертификата перед вводом кода.\n"
            + service.fingerprint
        )
        buf = io.BytesIO()
        qrcode.make(service.url).save(buf, format="PNG")
        pix = QPixmap()
        pix.loadFromData(buf.getvalue())
        qr.setPixmap(pix.scaled(172, 172))
        start.setEnabled(False)
        renew.setEnabled(True)

    def enable():
        ip = ips.currentText()
        if not ip:
            return w.error("Не найден IPv4 домашней сети.")
        start.setEnabled(False)
        w.job(
            lambda: service.start(ip),
            issued,
            lambda s: (w.error(s), start.setEnabled(True)),
        )

    def disable():
        service.stop()
        qr.clear()
        code.clear()
        details.setText("Панель выключена.")
        start.setEnabled(True)
        renew.setEnabled(False)
        refresh()

    start = button("Включить HTTPS", enable, "action")
    renew = button("Новый код", lambda: issued(service.sessions.issue()))
    renew.setEnabled(False)
    l.addWidget(row(ips, start, renew, button("Отключить", disable), None))
    l.addWidget(row(qr, code, None))
    l.addWidget(details)
    l.addWidget(label("АВТОРИЗОВАННЫЕ СЕАНСЫ", "tag"))
    l.addWidget(sessions)
    l.addWidget(
        row(button("Обновить список", refresh), button("Отозвать доступ", revoke), None)
    )
