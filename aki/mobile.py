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


def adapters():
    """Show only active LAN interfaces. Avoid making a VPN/VM the first choice."""
    import psutil

    try:
        stats = psutil.net_if_stats()
        interfaces = psutil.net_if_addrs()
    except (OSError, psutil.Error):
        # Missing permissions for optional remote control must not prevent
        # local text, voice or offline setup from starting.
        return []
    found = {}
    for name, items in interfaces.items():
        if name in stats and not stats[name].isup:
            continue
        virtual = bool(
            re.search(
                r"vpn|hyper-v|vEthernet|virtual|vmware|wireguard|tailscale|zerotier|hamachi|wsl|docker|tunnel|^tun|^tap|loopback|vbox",
                name,
                re.I,
            )
        )
        for item in items:
            ip = item.address
            if (
                item.family == socket.AF_INET
                and private(ip)
                and not ip.startswith("127.")
            ):
                found.setdefault(ip, (virtual, name))
    return [(ip, found[ip][1]) for ip in sorted(found, key=lambda ip: found[ip][0])]


def addresses():
    return [ip for ip, _ in adapters()]


def check_page(ip, port, certfile):
    """Verify the exact listener, leaf certificate, host header and packaged HTML.

    Make a direct connection. System HTTP proxies must not handle LAN secrets.
    """
    import ssl
    from http.client import HTTPSConnection

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    context.load_verify_locations(cafile=certfile)
    connection = HTTPSConnection(ip, port, timeout=4, context=context)
    try:
        connection.request("GET", "/")
        reply = connection.getresponse()
        html = reply.read(128 * 1024)
        if (
            reply.status != 200
            or reply.headers.get_content_type() != "text/html"
            or b'id="pair"' not in html
            or b'id="main"' not in html
            or b"/ready" not in html
        ):
            raise ValueError("Нет страницы сопряжения.")
    finally:
        connection.close()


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

    @app.post("/ready")
    async def ready(req: Request):
        # A page being fetched (e.g. QR preview) is not proof that its JS ran.
        if (
            req.headers.get("origin") != owner.url
            or req.headers.get("x-aki-page") != "1"
        ):
            raise HTTPException(403)
        if req.client.host != owner.ip:
            owner.page_seen.set()
        return {"ok": True}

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
        self.page_seen = threading.Event()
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
        result = self.w.voice.recognize(x)
        if result.get("confirm_only"):
            raise HTTPException(400, "Повторите команду. Распознавание неоднозначно.")
        return self.w.profile.authorize(result, True, self.w.engine.sleeping)

    def start(self, ip, port=8743):
        import uvicorn

        if self.thread and self.thread.is_alive():
            raise ValueError("Панель уже запущена.")
        self.cancel.clear()
        self.page_seen.clear()
        self.ip = ip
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
                try:
                    check_page(ip, port, opts["ssl_certfile"])
                except Exception as exc:
                    self.stop()
                    raise RuntimeError(
                        "Панель не прошла локальную проверку HTTPS. Проверьте сертификат и файл phone.html."
                    ) from exc
                if self.cancel.is_set():
                    break
                return self.sessions.issue()
            if not self.thread.is_alive():
                break
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("Панель не запущена. Проверьте адрес и порт.")

    def stop(self):
        self.cancel.set()
        self.sessions.revoke()
        self.page_seen.clear()
        if self.server:
            self.server.should_exit = True


def qr_bytes(url):
    """Integer module scale and a four-module quiet zone, without a pairing secret."""
    import io, qrcode

    code = qrcode.QRCode(box_size=6, border=4)
    code.add_data(url)
    code.make(fit=True)
    buf = io.BytesIO()
    code.make_image().save(buf, format="PNG")
    return buf.getvalue()


def panel(w):
    from .ui import row, label, button
    from .lan import firewall, PORT
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QListWidget,
        QMessageBox,
        QSizePolicy,
    )
    from PySide6.QtGui import QPixmap
    from PySide6.QtCore import Qt
    import sys

    w.mobile = service = Mobile(w)
    l = w.pages[8]
    ips = QComboBox()
    ips.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    ips.setMinimumContentsLength(17)
    ips.setAccessibleName("Адрес компьютера в домашней сети")
    qr = label()
    qr.setAccessibleName("QR-код локального HTTPS-адреса")
    details = label("", "muted", True)
    details.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    code = label("", "title", True)
    status_text = label("Пульт выключен", "tag", True)

    address = label()
    sessions = QListWidget()
    sessions.setMaximumHeight(100)
    sessions.setMinimumHeight(70)
    help_text = label(
        "Подключите телефон и ПК к одной домашней сети. Выберите Wi-Fi или Ethernet на ПК, затем включите HTTPS. На телефоне откройте QR-код в Safari или Chrome.",
        "muted",
        True,
    )
    l.addWidget(help_text)

    def reload_ips():
        selected = ips.currentData() or w.db.get("lan_address", "")
        ips.clear()
        for ip, name in adapters():
            ips.addItem(f"{name}   ·   {ip}", ip)
        ips.setCurrentIndex(max(0, ips.findData(selected)))
        start.setEnabled(ips.count() > 0)
        if not ips.count():
            status_text.setText(
                "Нет активного IPv4. Подключите домашнюю сеть и обновите список."
            )
        else:
            status_text.setText("Пульт выключен")

    def refresh():
        active = service.sessions.current()
        if [sessions.item(i).data(Qt.UserRole) for i in range(sessions.count())] != [
            key for key, _ in active
        ]:
            sessions.clear()
            for key, ip in active:
                sessions.addItem(ip + "   •   " + key[:8])
                sessions.item(sessions.count() - 1).setData(Qt.UserRole, key)
            if active:
                sessions.setCurrentRow(0)
        revoke_button.setEnabled(bool(active))
        if renew.isEnabled():
            status_text.setText(
                "Пульт подключён"
                if active
                else "Страница открыта · введите код на телефоне"
                if service.page_seen.is_set()
                else "HTTPS проверен на ПК · ожидаю телефон"
            )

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
                f"Код   {service.sessions.pin}   ·   {seconds // 60}:{seconds % 60:02}"
            )
        else:
            code.setText("Код использован или истёк")
        refresh()

    w.phone_heartbeat = heartbeat

    def revoke():
        if item := sessions.currentItem():
            service.sessions.revoke(item.data(Qt.UserRole))
            refresh()

    def issued(_pin):
        if service.cancel.is_set():
            return
        w.db.set("lan_address", service.ip)
        address.setText(service.url)
        # Group the fingerprint so narrow displays can wrap it without truncation.
        fp = service.fingerprint.split(":")
        details.setText(
            "Сверьте SHA-256 сертификата перед вводом кода.\n"
            + "  ".join(":".join(fp[i : i + 4]) for i in range(0, len(fp), 4))
        )
        pix = QPixmap()
        pix.loadFromData(qr_bytes(service.url))
        qr.setPixmap(pix)
        pair_row.show()
        start.setEnabled(False)
        renew.setEnabled(True)
        stop.setEnabled(True)
        heartbeat()

    def failed(msg):
        disable()
        w.error(msg)

    def enable():
        ip = ips.currentData()
        if not ip or ip not in addresses():
            reload_ips()
            return w.error("Адрес изменился. Выберите активную сеть.")
        start.setEnabled(False)
        ips.setEnabled(False)
        rescan.setEnabled(False)
        status_text.setText("Проверяю страницу по HTTPS…")
        w.job(lambda: service.start(ip, PORT), issued, failed)

    def disable():
        service.stop()
        pair_row.hide()
        qr.clear()
        code.clear()
        details.clear()
        address.clear()
        ips.setEnabled(True)
        rescan.setEnabled(True)
        renew.setEnabled(False)
        stop.setEnabled(False)
        reload_ips()
        refresh()

    start = button("Включить HTTPS", enable, "action")
    rescan = button("Обновить сети", reload_ips)
    renew = button("Новый код", lambda: issued(service.sessions.issue()))
    renew.setEnabled(False)
    stop = button("Отключить", disable)
    stop.setEnabled(False)
    copy_address = button(
        "Копировать адрес",
        lambda: QApplication.clipboard().setText(service.url),
        "chip",
    )
    revoke_button = button("Отозвать доступ", revoke)
    revoke_button.setEnabled(False)
    l.addWidget(row(ips, rescan, start))
    l.addWidget(row(status_text, renew, stop))
    from .ui import column
    from PySide6.QtWidgets import QWidget

    connect_card = QWidget()
    connect_layout = column(connect_card)
    connect_layout.addWidget(code)
    connect_layout.addWidget(address)
    connect_layout.addWidget(row(copy_address, None))
    pair_row = row(qr, connect_card)
    pair_row.hide()
    l.addWidget(pair_row)
    l.addWidget(details)
    l.addWidget(
        label(
            "Страница не открывается? Введите полный адрес с https:// и портом вручную. Проверьте, что телефон видит ПК в той же сети, без гостевой изоляции и VPN. На ПК нужен частный профиль сети.",
            "muted",
            True,
        )
    )
    if sys.platform == "win32" and getattr(sys, "frozen", False):

        def change_rule(remove):
            ip = ips.currentData()
            if not ip:
                return w.error("Выберите локальный адрес.")
            question = (
                f"Удалить правило AKI для {ip}:{PORT}?"
                if remove
                else f"Разрешить входящие подключения к этому AKI.exe на {ip}:{PORT} по TCP только из локальной подсети в частном профиле Windows?\n\nПравило останется после остановки пульта. Для удаления используйте «Убрать правило»."
            )
            if (
                QMessageBox.question(
                    w,
                    "Брандмауэр Windows",
                    question + "\n\nWindows запросит подтверждение.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return

            def finish(text):
                rules.setEnabled(True)
                result.setText(text)

            rules.setEnabled(False)
            w.job(
                lambda: firewall(ip, remove),
                lambda _: finish(
                    "Правило удалено."
                    if remove
                    else "Правило добавлено. Откройте адрес на телефоне ещё раз."
                ),
                finish,
            )

        rules = row(
            button("Разрешить в частной сети", lambda: change_rule(False)),
            button("Убрать правило", lambda: change_rule(True)),
            None,
        )
        result = label("", "muted", True)
        l.addWidget(rules)
        l.addWidget(result)
    l.addWidget(label("АВТОРИЗОВАННЫЕ СЕАНСЫ", "tag"))
    l.addWidget(sessions)
    l.addWidget(row(button("Обновить список", refresh), revoke_button, None))
    reload_ips()
