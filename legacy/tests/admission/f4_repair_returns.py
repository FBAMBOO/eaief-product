"""Exercise the remediation handoff offline; downloaded QA answers remain in a disposable folder."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from f4_repairs import pending_batch, validate


def run():
    packet=pending_batch()
    pending=[i for i in packet["items"] if i["pending"]]
    html=ROOT/"evidence/admission/confirmation-workbench.html"
    results=[]
    with TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        for width in (390,1365):
            ctx=browser.new_context(offline=True,accept_downloads=True,viewport={"width":width,"height":850})
            page=ctx.new_page()
            errors=[]
            page.on("pageerror",lambda err:errors.append(str(err)))
            page.goto(html.as_uri())
            page.click("#show-f4")
            assert page.locator("#f4-repair-items article").count()==len(pending)
            assert page.locator("#f4-repair-export").is_disabled()
            if pending:
                for i in pending:
                    page.select_option("#repair-"+i["node_id"],"DEFER")
                with page.expect_download() as downloaded:
                    page.click("#f4-repair-export")
                dst=Path(tmp)/"qa-only.json"
                downloaded.value.save_as(dst)
                answer=validate(dst.read_bytes())
                assert [(r["node_id"],r["target_sha256"],r["decision"]) for r in answer["decisions"]]==[
                    (i["node_id"],i["target_sha256"],"DEFER") for i in pending]
                answer["decisions"][0]["target_sha256"]="0"*64
                try:validate(json.dumps(answer).encode())
                except ValueError:pass
                else:raise AssertionError("Changed candidate was accepted")
            assert not errors and page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
            results.append(dict(width=width,verified_candidates=len(pending),errors=errors))
            ctx.close()
        browser.close()
    print(json.dumps(dict(tested_at=datetime.now(timezone.utc).isoformat(),viewports=results,
                          html_sha256=sha256(html.read_bytes()).hexdigest(),authority_grants_created=0)))


if __name__=="__main__":
    run()
