"""Exercise the English offline workbench with synthetic input and inspect its exported response."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright


def run(executable=None):
    template = Path(__file__).resolve().parents[1] / "ops/confirmation_ui/reference.html"
    model = {
        "revision": "synthetic-check", "baseline": "0" * 64, "ledger": "1" * 64,
        "rows": [{"key": "F3", "title": "Synthetic read-only pilot", "state": "Pending",
                  "role": "Independent reviewer", "pending": True, "decision": True,
                  "material": "Synthetic evidence", "waiting": "", "links": "", "shared": False}],
    }
    with TemporaryDirectory(prefix="eaief-workbench-check-") as temp, sync_playwright() as driver:
        page_file = Path(temp) / "workbench.html"
        page_file.write_text(template.read_text(encoding="utf-8").replace("<!--MODEL-->", json.dumps(model)), encoding="utf-8")
        browser = driver.chromium.launch(executable_path=executable, headless=True)
        try:
            for width in (1280, 390):
                with browser.new_context(offline=True, accept_downloads=True, viewport={"width": width, "height": 850}) as context:
                    page = context.new_page()
                    errors, network = [], []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("request", lambda request: network.append(request.url) if request.url.startswith(("http:", "https:")) else None)
                    page.goto(page_file.as_uri())
                    page.get_by_role("button", name="Export completed items").click()
                    assert "Enter your name and role" in page.locator("#status").inner_text()
                    page.get_by_text("F3 Synthetic read-only pilot · Pending", exact=True).click()
                    page.get_by_label("F3 decision and evidence reference").fill("Synthetic review requested.")
                    page.get_by_label("Respondent and role").fill("Synthetic reviewer")
                    with page.expect_download() as receipt:
                        page.get_by_role("button", name="Export completed items").click()
                    payload = json.loads(receipt.value.path().read_bytes())
                    assert receipt.value.suggested_filename.startswith("EAIEF-reference-environment-response-")
                    assert payload["schema"] == "eaief-reference-response-v1"
                    assert payload["items"] == {"F3": "Synthetic review requested."}
                    assert payload["baseline"] == model["baseline"] and payload["ledger"] == model["ledger"]
                    assert not errors and not network, (errors, network)
                    print(f"Verified offline workbench entry and JSON export at {width}px.")
        finally:
            browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--browser", help="Path to an installed Chromium executable")
    run(cli.parse_args().browser)
