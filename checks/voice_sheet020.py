"""Check the handoff worksheet in an offline Chromium context. No real browser data."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from handoff.voice_sheet020 import build


def check(folder, screenshot):
    page_path = folder / "sheet.html"
    build(page_path)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("AKI_BROWSER"))
        try:
            context = browser.new_context(offline=True, accept_downloads=True)
            page = context.new_page()
            page.set_default_timeout(4000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on(
                "request",
                lambda r: None if r.url.startswith("file:") else errors.append(r.url),
            )
            page.set_content(page_path.read_text(encoding="utf-8"))
            for width, height in ((360, 780), (740, 470), (1120, 850)):
                page.set_viewport_size({"width": width, "height": height})
                assert page.evaluate("document.body.scrollWidth <= innerWidth")
                assert page.locator("#options button").count() == 6
            if screenshot:
                page.screenshot(path=screenshot, full_page=True)
            assert page.locator("#recall").inner_text() == "—"
            page.fill("#score", "1,20")
            page.click("#WAKE_FOUND")
            assert page.locator("#bar").get_attribute("value") == "0"
            page.fill("#score", "0,83")
            page.click("#WAKE_FOUND")
            page.click("#WAKE_CANDIDATE")
            page.click("#noise")
            assert page.locator("#bar").get_attribute("value") == "0"
            page.click("#NO_SPEECH")
            page.click("#quiet")
            assert "Эй" in page.locator("#phrase").inner_text()
            for code, count in (("WAKE_FOUND", 19), ("WAKE_MISS", 33)):
                for _ in range(count):
                    page.locator("#" + code).click()
            assert page.locator("#bar").get_attribute("value") == "54"
            assert page.locator("#recall").inner_text().startswith("19 / 20")
            assert page.locator("#miss").inner_text().startswith("1 / 20")
            assert page.locator("#false").inner_text().startswith("1 / 34")
            assert page.locator("#candidate").inner_text() == "1 / 54"
            result = folder / "results.tsv"
            with page.expect_download() as download:
                page.click("#save")
            download.value.save_as(result)
            text = result.read_text(encoding="utf-8-sig")
            assert len(text.splitlines()) == 55 and "0,83\tWAKE_FOUND\t1" in text
            assert page.is_visible("#saved") and "•" in page.inner_text("#quiet")
            page.click("#saved")
            assert "•" not in page.inner_text("#quiet")
            page.click("#noise")
            assert page.locator("#bar").get_attribute("value") == "1"
            page.once("dialog", lambda prompt: prompt.dismiss())
            page.set_input_files("#file", result)
            page.wait_for_function(
                "document.getElementById('answer').textContent.includes('отменена')"
            )
            assert page.locator("#bar").get_attribute("value") == "1"
            page.once("dialog", lambda prompt: prompt.accept())
            page.set_input_files("#file", result)
            page.wait_for_function(
                "document.getElementById('answer').textContent.includes('загружена')"
            )
            assert page.input_value("#score") == "0,83"
            page.click("#clear")
            assert page.locator("#bar").get_attribute("value") == "53"
            page.click("#WAKE_FOUND")
            result.write_text(
                text.replace("WAKE_FOUND", "invalid"), encoding="utf-8-sig"
            )
            page.set_input_files("#file", result)
            page.wait_for_function(
                "document.getElementById('answer').textContent.includes('Не удалось')"
            )
            assert page.locator("#recall").inner_text().startswith("19 / 20")
            assert not errors, errors
            print(
                "PASS offline sheet, widths 360/740/1120, 54 trials, TSV, invalid input"
            )
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshot", type=Path)
    with TemporaryDirectory() as temp:
        check(Path(temp), parser.parse_args().screenshot)
