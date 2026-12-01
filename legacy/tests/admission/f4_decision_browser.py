"""Exercise an explicitly selected test decision offline and pass the download to the actual reader."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from f4_materials import catalog
from f4_permits import validate


def run():
    defs=catalog()
    filed=ROOT/"evidence/admission/confirmation-workbench.html"
    with TemporaryDirectory(prefix="test-permit-browser-") as temp,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        for width in (390,1365):
            ctx=browser.new_context(offline=True,accept_downloads=True,viewport={"width":width,"height":880})
            page=ctx.new_page()
            errors=[]
            page.on("pageerror",lambda err:errors.append(str(err)))
            page.goto(filed.as_uri())
            page.click("#show-f4")
            page.locator("#f4-eligible").check()
            pending_ids={r["node_id"] for r in defs["items"] if r["permit_offer"]["eligible"] and (not r.get("registered_permit") or
                r["permit_offer"]["target"].get("integration_build") and r["permit_offer"]["target_sha256"]!=r["registered_permit"]["target_sha256"])}
            assert page.locator("#f4-list button").count()==len(pending_ids)
            if not pending_ids:
                assert page.locator("#f4-decisions-export").is_disabled()
                page.locator("#f4-eligible").uncheck()
                filed_row=next(r for r in defs["items"] if r.get("registered_permit"))
                page.fill("#f4-search",filed_row["node_id"])
                assert filed_row["registered_permit"]["receipt"] in page.locator("#f4-detail").inner_text()
                assert page.locator("#f4-permit-decision").count()==0 and not errors
                ctx.close()
                continue
            page.locator("#f4-list button").first.click()
            agreed=page.locator('#f4-list [aria-current="true"]').get_attribute("data-node")
            page.select_option("#f4-permit-decision","APPROVE")
            page.click("#f4-decisions-export")
            assert "Time" in page.locator("#f4-feedback").inner_text()
            now=datetime.now(timezone(timedelta(hours=8)))
            page.locator("#f4-permit-start").fill((now-timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M"))
            page.locator("#f4-permit-end").fill((now+timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"))
            with page.expect_download() as pending:page.click("#f4-decisions-export")
            path=Path(temp)/("decision-"+str(width)+".json")
            pending.value.save_as(path)
            doc=validate(path.read_bytes(),defs)
            assert len(doc["decisions"])==1 and doc["decisions"][0]["node_id"]==agreed
            assert doc["decisions"][0]["decision"]=="APPROVE" and not errors
            listed=page.locator("#f4-list button")
            ids=[listed.nth(i).get_attribute("data-node") for i in range(listed.count())]
            if len(ids)==2:
                page.locator("#f4-batch summary").click()
                page.locator("#f4-apply-filtered").click()
                with page.expect_download() as pending:page.click("#f4-decisions-export")
                pending.value.save_as(path)
                batch=validate(path.read_bytes(),defs)["decisions"]
                assert {v["node_id"] for v in batch}==set(ids)
                for item in batch:
                    row=next(r for r in defs["items"] if r["node_id"]==item["node_id"])
                    if "integration_build" in row["permit_offer"]["target"]:
                        assert item["target_sha256"]!=row["registered_permit"]["target_sha256"]
                        assert item["target"]["integration_build"]==row["permit_offer"]["target"]["integration_build"]
            if len(ids)>2:
                listed.nth(1).click();page.select_option("#f4-permit-decision","DEFER")
                listed.first.click();page.locator("#f4-batch summary").click()
                page.locator("#f4-apply-filtered").click()
                with page.expect_download() as pending:page.click("#f4-decisions-export")
                pending.value.save_as(path)
                batch=validate(path.read_bytes(),defs)["decisions"]
                assert {r["node_id"] for r in batch}==set(ids)
                assert all(r["decision"]==("DEFER" if r["node_id"]==ids[1] else "APPROVE") for r in batch)
            assert page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
            ctx.close()
        browser.close()
    print("Current permit actions verified in two offline viewports")


if __name__=="__main__":
    run()
