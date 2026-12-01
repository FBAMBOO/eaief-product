"""Round-trip the consolidated offline workbench in isolated browser profiles."""
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import url2pathname

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
from decision_bundle import original_form, unpack
import build_final_confirmation as builder


PAGE = ROOT / "evidence/admission/central-confirmation-workbench.html"
OWNER = "eaief-ac-owner-decisions-v1"
MATERIALS = "eaief-final-confirmation-materials-v1"
CASES = {"T-AC02-N", "T-AC09-P", "T-AC10-P", "T-AC10-N",
         "T-AC10-R", "T-AC11-P", "T-AC11-N"}
GATES = {"F2", "F3", "F4", "F5"}


def reveal(page, control):
    panel = control.locator('xpath=ancestor::section[starts-with(@id, "panel-")][1]')
    if panel.count() and not panel.is_visible():
        item_id = panel.get_attribute("id").removeprefix("panel-")
        page.locator("#nav-" + item_id).click()
    for group in control.locator("xpath=ancestor::details").all():
        if group.get_attribute("open") is None:
            group.locator(":scope > summary").click()


def download(page, path):
    with page.expect_download() as pending:
        page.locator("#final-export").click()
    pending.value.save_as(path)
    return path.read_bytes()


def run_width(browser, width, folder):
    context = browser.new_context(offline=True, accept_downloads=True,
                                  viewport={"width": width, "height": 880})
    page = context.new_page()
    errors, offsite = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: offsite.append(request.url)
            if request.url.startswith(("http:", "https:")) else None)
    page.goto(PAGE.as_uri())
    packet = json.loads(page.locator("#final-model").text_content())
    model = packet["model"]
    sign = page.locator("#final-sign")
    states = page.locator("select[data-item-id]")
    guidance = page.locator("#workbench-guidance").inner_text()
    if packet["offer"]:
        assert sign.input_value() == ""
        assert "decide SIGN-AC12 first" in guidance
    else:
        assert sign.count() == 0
        assert "It’s up to you" not in guidance
    with_decision = bool(packet["offer"]) and width > 500
    assert all(not state.input_value() for state in states.all())
    ids = set(states.evaluate_all("(nodes) => nodes.map(node => node.dataset.itemId)"))
    assert CASES | GATES <= ids
    if packet.get("direction"):
        assert set(packet["direction"]["material_ids"]) == ids and "all 14 items" in guidance and "Accepted" in guidance
        assert page.locator("#panel-SIGN-AC12").get_by_role("link", name="View the owner's original statement").is_visible()
        assert "Item 0 of proposed additional material" == page.locator("#response-count").inner_text()
        assert page.locator("#progress-track").is_hidden()
        for item_id in ids:
            panel = page.locator("#panel-" + item_id)
            assert "This item has been allowed to synthesize as far as it is concerned" in panel.text_content()
            assert "Select Fill" in panel.text_content()
        followup = packet["direction"].get("followup")
        if followup:
            assert set(followup["items"]) == ids | {"SIGN-AC12"}
            for item_id, result in followup["items"].items():
                evidence = page.locator("#panel-" + item_id + " .scoped-evidence")
                assert result["local_result"] in evidence.text_content()
                assert result["remaining"] in evidence.text_content()
                links = evidence.locator("a").all()
                assert 2 <= len(links) <= 3 and "Everything" in links[-1].text_content()
                hrefs = evidence.locator("a").evaluate_all("(links) => links.map(a => a.href)")
                assert all(Path(url2pathname(urlsplit(u).path)).is_file() for u in hrefs)
        else:
            assert "Pending verification" in page.locator("#panel-F4").text_content()
    csp = page.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content")
    assert "connect-src 'none'" in csp
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#final-export").is_disabled()
    assert len({entry["id"] for entry in model["materials"]}) == 33
    page.locator("#nav-sources").click()
    sources = page.locator("#panel-sources")
    assert sources.is_visible()
    source_text = sources.text_content()
    for entry in model["materials"]:
        assert entry["id"] in source_text
    for url in page.locator("#panels a").evaluate_all("(nodes) => nodes.map(node => node.href)"):
        target = urlsplit(url)
        assert target.scheme == "file" and Path(url2pathname(target.path)).is_file(), url
    if with_decision:
        reveal(page, sign)
        sign.select_option("DEFER")
        only = unpack(download(page, folder / "single-decision.json"))
        assert set(only) == {OWNER}
        sign.select_option("")

    fields = page.locator("textarea[data-field-id]")
    filled = next(field for field in fields.all() if field.input_value().strip())
    reveal(page, filled)
    correction = f"Offline interface returns · Controlled Index {width}"
    filled.fill(correction)
    page.locator("#final-export").click()
    assert filled.is_visible(), "A changed entry must be revisited before exporting"
    panel = filled.locator('xpath=ancestor::section[starts-with(@id, "panel-")][1]')
    item_id = panel.get_attribute("id").removeprefix("panel-")
    submitted = ids if width > 500 else {item_id}
    for state in states.all():
        if state.get_attribute("data-item-id") not in submitted:
            continue
        reveal(page, state)
        state.select_option("PROVIDED" if state.get_attribute("data-item-id") == item_id else "PENDING")
    if with_decision:
        reveal(page, sign)
        sign.select_option("DEFER")

    page.reload()
    assert filled.input_value() == correction
    expected = {key: ("PROVIDED" if key == item_id else "PENDING") for key in submitted}
    assert all(state.input_value() == expected.get(state.get_attribute("data-item-id"), "")
               for state in states.all())
    if packet["offer"]:
        assert sign.input_value() == ("DEFER" if with_decision else "")
    raw = download(page, folder / f"consolidated-{width}.json")
    forms = unpack(raw)
    assert set(forms) == ({MATERIALS, OWNER} if with_decision else {MATERIALS})
    items = json.loads(forms[MATERIALS])["items"]
    assert {row["id"]: row["status"] for row in items} == expected
    assert any(correction in row["fields"].values() for row in items)
    if OWNER in forms:
        assert original_form(raw, OWNER) == forms[OWNER]
        decision, = json.loads(forms[OWNER])["decisions"]
        assert decision["node_id"] == "SIGN-AC12" and decision["decision"] == "DEFER"
    assert not errors and not offsite, (errors, offsite)
    context.close()


def check_historical_modes(browser, folder):
    filed = next((r for r in builder.registered() if r["node_id"] == "SIGN-AC12"), None)
    direction = builder.registered_direction(filed)
    if not direction:
        return
    raw_reference = builder.read_reference
    read_bytes = Path.read_bytes
    def old_receipt(base, ref, pattern):
        result = raw_reference(base, ref, pattern)
        if ref["path"].endswith("/subject"):
            result = {k: v for k, v in result.items() if k not in ("chat_source", "scope_direction")}
        return result
    archives = [direction["chat_source"], direction["record"]]
    if direction["followup"]:
        archives.append(direction["followup"]["index"])
        archives.append(direction["followup"]["items"]["F5"]["materials"][0]["path"])
    for artifact in archives:
        changed = (ROOT / artifact).resolve()
        def changed_bytes(path):
            return read_bytes(path) + (b" " if path.resolve() == changed else b"")
        with patch.object(Path, "read_bytes", changed_bytes):
            try:
                builder.registered_direction(filed)
            except ValueError as error:
                assert "Summary" in str(error)
            else:
                raise AssertionError("Changed enrolled bytes cannot authorize the workbench")
    archive = (ROOT / filed["response"]).with_name("workbench-as-shown.html")
    shown, = re.findall(r'<script id="final-model" type="application/json">(.*?)</script>',
                        archive.read_text(encoding="utf8"), re.DOTALL)
    previous = json.loads(shown)["offer"]
    with patch.object(builder, "offers", return_value=[previous]), patch.object(builder, "registered", return_value=[]):
        preview = folder / "before-registration.html"
        preview.write_text(builder.render(), encoding="utf8")
    with browser.new_context(offline=True, accept_downloads=True) as context:
        page = context.new_page()
        page.goto(preview.as_uri())
        assert "decide SIGN-AC12 first" in page.locator("#workbench-guidance").inner_text()
        page.select_option("#final-sign", "DEFER")
        raw = download(page, folder / "historical-preview.json")
        decision, = json.loads(original_form(raw, OWNER))["decisions"]
        assert decision == {"node_id": "SIGN-AC12", "target_sha256": previous["target_sha256"], "decision": "DEFER"}
        try:
            unpack(raw)
        except ValueError:
            pass
        else:
            raise AssertionError("A decision for a filed target cannot re-enter the live queue")
        with patch.object(builder, "read_reference", side_effect=old_receipt):
            legacy = folder / "old-receipt.html"
            legacy.write_text(builder.render(), encoding="utf8")
        page.goto(legacy.as_uri())
        assert "Accepted" in page.locator("#workbench-guidance").inner_text()
        assert "all 14 items" not in page.locator("#workbench-guidance").inner_text()
        assert page.locator("#final-sign").count() == 0
        assert "This item is approved" not in page.locator("#panel-F4").text_content()


def run():
    with TemporaryDirectory(prefix="eaief-final-workbench-") as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        for width in (390, 1365):
            run_width(browser, width, Path(temp))
        check_historical_modes(browser, Path(temp))
        browser.close()
    print("Verified offline mobile and desktop drafts, materials-only and SIGN-AC12 round trips.")


if __name__ == "__main__":
    run()
