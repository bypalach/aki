"""Opt-in end-to-end mobile test with a throwaway, pinned loopback certificate."""

import base64, hashlib, os, socket
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from aki.assistant import create
from aki.mobile import Mobile
from aki.storage import Store


@pytest.mark.skipif(
    not os.getenv("AKI_BROWSER"), reason="Set AKI_BROWSER to Chromium executable"
)
def test_phone_browser(tmp_path):
    from playwright.sync_api import sync_playwright, expect

    e = create(Store(tmp_path))
    w = SimpleNamespace(
        engine=e, db=e.db, scenarios=e.scenarios, bus=Mock(), refresh=Mock()
    )
    mobile = Mobile(w)
    seen = []

    def decode(data):
        assert 8000 <= len(data) <= 480000 and len(data) % 2 == 0
        seen.append(len(data))
        return "посчитай 9*7"

    mobile.decode = decode
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    pin = mobile.start("127.0.0.1", port)
    try:
        cert = x509.load_pem_x509_certificate(
            (tmp_path / "phone-cert.pem").read_bytes()
        )
        spki = cert.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        digest = base64.b64encode(hashlib.sha256(spki).digest()).decode("ascii")
        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=os.environ["AKI_BROWSER"],
                args=[
                    "--ignore-certificate-errors-spki-list=" + digest,
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                ],
            )
            page = browser.new_page(
                viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
            )
            page.set_default_timeout(6000)
            page.goto(mobile.url)
            page.fill("#pin", pin)
            page.click("#pair button")
            expect(page.locator("#stats")).to_contain_text("ЦП")
            page.fill("#text", "Аки, посчитай 6*7")
            page.click("#send button")
            expect(page.locator("#answer")).to_have_text("42")
            page.screenshot(path=tmp_path / "phone.png", full_page=True)
            e.desktop.media = Mock(side_effect=lambda control: "Получено " + control)
            for text, control in (
                ("Играть", "play"),
                ("Пауза", "pause"),
                ("Пауза", "pause"),
                ("Далее", "next"),
                ("Назад", "previous"),
            ):
                with page.expect_response(
                    lambda response: response.url.endswith("/command")
                ):
                    page.get_by_role("button", name=text, exact=True).click()
                expect(page.locator("#answer")).to_have_text("Получено " + control)
            assert [args[0][0] for args in e.desktop.media.call_args_list] == [
                "play",
                "pause",
                "pause",
                "next",
                "previous",
            ]
            for width in (320, 360, 390, 430):
                page.set_viewport_size({"width": width, "height": 780})
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=window.innerWidth"
                )
            page.set_viewport_size({"width": 390, "height": 844})
            page.click("#mic")
            page.wait_for_selector("#cancel:visible")
            page.click("#cancel")
            expect(page.locator("#answer")).to_have_text("Запись отменена.")
            assert not seen
            page.click("#mic")
            page.wait_for_selector("#cancel:visible")
            page.wait_for_timeout(
                850
            )  # collect PCM from Chromium's simulated capture source
            page.click("#mic")
            expect(page.locator("#answer")).to_have_text("63")
            assert len(seen) == 1
            e.scenarios.save(
                dict(
                    name="Тест",
                    phrases=["Проверка отмены"],
                    steps=["ждать 10", "таймер на минуту"],
                    reply="Готово",
                    condition="Всегда",
                    hotkey="",
                )
            )
            page.fill("#text", "Проверка отмены")
            page.click("#send button")
            expect(page.locator("#stopCommand")).to_be_visible()
            page.click("#stopCommand")
            expect(page.locator("#answer")).to_contain_text("Отменено.")
            expect(page.locator("#stopCommand")).to_be_hidden()
            assert not e.db.rows("alarm")
            page.context.set_offline(True)
            page.click("#refresh")
            expect(page.locator("#answer")).to_contain_text("Связь с ПК потеряна")
            page.context.set_offline(False)
            # A desktop revocation during recording must end the capture and
            # require fresh pairing. No part of the second recording is sent.
            page.click("#mic")
            expect(page.locator("#cancel")).to_be_visible()
            mobile.sessions.revoke()
            page.click("#refresh")
            expect(page.locator("#connect")).to_be_visible()
            expect(page.locator("#mic")).to_have_text("Говорить")
            assert len(seen) == 1 and not mobile.sessions.current()
            page.fill("#pin", mobile.sessions.issue())
            page.click("#pair button")
            expect(page.locator("#stats")).to_contain_text("ЦП")
            expect(page.locator("#stopCommand")).to_be_hidden()
            with page.expect_response(
                lambda response: response.url.endswith("/logout")
            ):
                page.click("#exit")
            page.wait_for_selector("#connect:visible")
            assert not mobile.sessions.current()
            browser.close()
    finally:
        mobile.stop()
        mobile.thread.join(4)
        e.db.close()
