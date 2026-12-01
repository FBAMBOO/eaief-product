"""Replay the generated offline form in a fresh Chrome profile and verify downloaded bytes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
import f4_materials as materials


def exercise(chrome, html, definitions, temp, width):
    context = chrome.new_context(viewport={"width":width,"height":850},accept_downloads=True)
    page = context.new_page()
    page.set_default_timeout(5000)
    network,errors,checks = [],[],[]
    page.on("request",lambda request:network.append(request.url) if request.url.startswith(("http:","https:","ws:","wss:")) else None)
    page.on("pageerror",lambda error:errors.append(str(error)))
    def check(name,value):
        if not value:
            raise AssertionError(f"{width}: {name}")
        checks.append(name)
    first,second = "S-SCOPE-W12-A01","S-SCOPE-W12-F22"
    try:
        page.goto(html.resolve().as_uri(),wait_until="load")
        check("49 scope decisions pending or filed", page.locator("#scope-candidates article, #registered-incremental article").count()==49)
        page.click("#show-owner")
        check("14 existing owner decisions",page.locator("#owner-candidates article").count()==14)
        page.click("#show-f4")
        page.locator("#f4-eligible").uncheck()
        pending=sum(row["permit_offer"]["eligible"] and
            row.get("registered_permit",{}).get("target_sha256")!=row["permit_offer"]["target_sha256"] for row in definitions["items"])
        check("frozen F4 objects and current directly pending count",page.locator("#f4-list button").count()==83
              and f"Current {pending} items" in page.inner_text("#f4-total"))
        check("empty form cannot issue output",page.is_disabled("#f4-export"))
        page.fill("#f4-search","W12-H01")
        check("blocked H01 is read-only",page.locator("#f4-detail input,#f4-detail select,#f4-detail textarea").count()==0)
        for key in ("ENTRY-I-EVALUATION","ENTRY-I-MODEL"):
            page.get_by_role("button",name="Open "+key).click()
            check("legacy deep link "+key,page.inner_text("#detail .item-id")==key and page.locator("#item-list button").count()==8)
            page.click("#show-f4")
        page.fill("#f4-search",first)
        check("form detail visible and fields named",page.is_visible("#f4-needed") and page.get_by_label("Material status",exact=True).is_visible())
        check("no horizontal scroll",page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
        page.select_option("#f4-status","PENDING")
        page.fill("#f4-account_ref","password=qa-placeholder")
        page.click("#f4-export")
        check("obvious credential cannot export","remove" in page.inner_text("#f4-feedback"))
        page.fill("#f4-account_ref","")
        page.fill("#f4-needed","pending controlled material index")
        page.fill("#f4-search",second)
        page.select_option("#f4-target_mode","ISOLATED")
        page.fill("#f4-subject_sha256","bad")
        page.click("#f4-export")
        check("bad object hash remains editable","64" in page.inner_text("#f4-feedback") and page.input_value("#f4-subject_sha256")=="bad")
        page.fill("#f4-subject_sha256","f"*64)
        page.fill("#f4-oracle_ref","synthetic/frozen-oracle")
        page.fill("#f4-window_start","2026-11-25T12:01")
        page.fill("#f4-window_end","2026-11-25T12:00")
        page.click("#f4-export")
        check("invalid window flagged","End Time" in page.inner_text("#f4-feedback"))
        page.fill("#f4-window_end","")
        check("isolated partial covers no organization case",page.locator("#f4-detail :required").count()==0)
        with page.expect_download() as downloaded:
            page.click("#f4-export")
        export = temp/f"output-{width}.json"
        downloaded.value.save_as(export)
        actual = materials.validate(export.read_bytes(),definitions)
        data = json.loads(export.read_bytes())
        check("direct browser-to-intake exact objects",set(row["node_id"] for row in actual["items"])=={first,second})
        rowmap = {r["node_id"]:r["material"] for r in data["entries"]}
        check("only chosen material present; prior item persists",rowmap[first]=={"status":"PENDING","needed":"pending controlled material index"}
              and rowmap[second]==dict(target_mode="ISOLATED",subject_sha256="f"*64,oracle_ref="synthetic/frozen-oracle",window_start="2026-11-25T12:01"))
        record = materials.record(export.read_bytes(),definitions,temp/f"inbox-{width}")
        check("browser output archived without authority",record["permission_grants"]==0 and record["stage_acceptances"]==0 and not record["authority_verified"])
        page.click("#f4-sites")
        check("original site group accessible",page.locator("#item-list button").count()==8 and page.input_value("#group-select")=="site")
        check("zero external requests and javascript errors",not network and not errors)
        return dict(width=width,checks=checks,export_sha256=actual["response_sha256"],submitted_items=2,external_requests=network,javascript_errors=errors)
    finally:
        context.close()


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--chrome",type=Path,default=Path("C:/Program Files/Google/Chrome/Application/chrome.exe"))
    cli.add_argument("--page",type=Path,default=ROOT/"evidence/admission/confirmation-workbench.html")
    args = cli.parse_args()
    definitions = materials.catalog()
    with TemporaryDirectory(prefix="eaief-f4-browser-") as folder, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.chrome),headless=True)
        try:
            screens = [exercise(browser,args.page,definitions,Path(folder),w) for w in (1365,390)]
            print(json.dumps(dict(checked_at=datetime.now(timezone.utc).isoformat(),chrome=browser.version,
                                  html_sha256=materials.hashfile(args.page),screens=screens),indent=2))
        finally:
            browser.close()
