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
                args=["--ignore-certificate-errors-spki-list=" + digest],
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
            for width in (320, 360, 390, 430):
                page.set_viewport_size({"width": width, "height": 780})
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=window.innerWidth"
                )
            page.click("#exit")
            page.wait_for_selector("#connect:visible")
            assert not mobile.sessions.current()
            browser.close()
    finally:
        mobile.stop()
        mobile.thread.join(4)
        e.db.close()
