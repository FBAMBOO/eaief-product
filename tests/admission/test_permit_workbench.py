"""Exercise F4 preparation and navigation without reading real browser storage."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
from build_confirmation import render
from dispatch import load_release


def main():
    with TemporaryDirectory() as temporary, sync_playwright() as playwright:
        folder = Path(temporary)
        page_file = folder / "workbench.html"
        page_file.write_bytes(render().encode("utf-8"))
        chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
        browser = playwright.chromium.launch(executable_path=str(chrome), headless=True)
        page = browser.new_context(offline=True, viewport={"width":390,"height":840}).new_page()
        errors = []
        page.on("pageerror", lambda error:errors.append(str(error)))
        page.goto(page_file.as_uri())
        page.locator("#show-f4").click()
        data = page.evaluate("window.EAIEF.data.f4Preparation")
        _, nodes, _, dag, cards, _ = load_release(ROOT.parent / "EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip",
                                                  ROOT.parent / "EAIEF_F2_E3_zh.zip")
        rows = {r["node_id"]:r for r in data["items"]}
        assert {key for key, row in nodes.items() if row["level"]=="F4_TEST_PERMISSION"} == rows.keys()
        assert data["dag_sha256"] == dag
        for key, item in rows.items():
            node = nodes[key]
            assert item["operation"] == node["detail"]["operation"] and item["reference"] == node["reference"]
            assert item["independent_role"] == cards[item["card_id"]]["review"]["reviewer"]
        page.locator("#f4-eligible").uncheck()
        assert page.locator("#f4-list button").count() == len(rows)
        assert page.locator("#f4-export").is_disabled()
        first,second = [k for k,v in rows.items() if v["status"]=="AWAIT_AUTHORITY"][:2]
        page.locator("#f4-search").fill(first)
        assert page.locator("#f4-list button").count()==1
        page.locator("#f4-authority_ref").fill("public-reference-003")
        page.locator("#f4-target_mode").select_option("ISOLATED")
        page.locator("#f4-window_start").fill("2027-01-04T10:30")
        page.locator("#f4-search").fill(second)
        page.locator("#f4-status").select_option("PENDING")
        page.locator("#f4-search").fill(first)
        assert page.locator("#f4-authority_ref").input_value()=="public-reference-003"
        page.locator("#f4-window_end").fill("2027-01-04T08:30")
        page.locator("#f4-export").click()
        assert "The end time must be later than the start time." in page.locator("#f4-feedback").inner_text()
        page.locator("#f4-window_end").fill("2027-01-04T13:30")
        with page.expect_download() as pending:
            page.locator("#f4-export").click()
        target = folder / "return.json"
        pending.value.save_as(target)
        doc = json.loads(target.read_bytes())
        assert doc["effectiveness"]=="MATERIALS_ONLY" and doc["packet_sha256"]==data["packet_sha256"]
        assert [(r["node_id"],r["definition_sha256"]) for r in doc["entries"]] == [
            (key,rows[key]["definition_sha256"]) for key in (first,second)]
        assert doc["entries"][1]["material"] == {"status":"PENDING"}
        page.locator("#f4-search").fill("W12-H01")
        assert page.locator("#f4-detail").get_by_text("Waiting for prerequisites", exact=False).is_visible()
        assert not page.locator("#f4-authority_ref").count()
        page.locator("#f4-detail").get_by_role("button", name="Open ENTRY-I-EVALUATION").click()
        assert page.locator("#legacy-view").is_visible()
        assert "ENTRY-I-EVALUATION" in page.locator("#detail").inner_text()
        assert page.locator("#item-list button").count()==8
        assert not errors, errors
        browser.close()
        print(json.dumps(dict(catalog=data["packet_sha256"], page_sha256=sha256(page_file.read_bytes()).hexdigest(),
                              states=Counter(r["status"] for r in rows.values()), mobile=True, errors=errors,
                              exported=len(doc["entries"]), historic_site_rows=8, dated_window_validated=True)))


if __name__ == "__main__":
    main()
