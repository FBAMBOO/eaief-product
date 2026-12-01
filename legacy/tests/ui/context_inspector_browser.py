"""Exercise U04 through a real browser while the disposable source and its grants change."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys

from playwright.sync_api import expect, sync_playwright


def main():
    settings=json.load(sys.stdin)
    source=Path(settings["source"])
    origin="http://127.0.0.1:"+str(settings["port"])
    observations=[]
    def change(sql,params=()):
        with closing(sqlite3.connect(source)) as db,db:
            db.execute(sql,params)
    with sync_playwright() as driver:
        browser=driver.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        page=browser.new_page()
        page.add_init_script("""window.seen=[];new MutationObserver(()=>{const state=document.querySelector('#view-state')?.dataset.state;
                               if(state && !window.seen.includes(state))window.seen.push(state)}).observe(document,{subtree:true,attributes:true,childList:true});""")
        page.goto(origin+"/workspace/U04#ticket="+settings["ticket"])
        state=page.locator("#view-state")
        def reached(want):
            expect(state).to_have_attribute("data-state",want,timeout=90000)
            observations.append(want)
        reached("ready")
        row=page.locator('button[data-id="capacity-morning"]')
        row.press("Enter")
        page.select_option("#operation","inspect")
        page.locator("#apply").press("Enter")
        expect(page.locator("#action-result")).to_contain_text("hard_atoms",timeout=90000)
        displayed=json.loads(page.locator("#action-result").inner_text())["summary"]
        with page.expect_download() as pending:
            page.locator("#export").press("Enter")
        pending.value.save_as(settings["csv"])
        page.select_option("#locale","en")
        expect(page.locator("html")).to_have_attribute("lang","en")
        page.select_option("#zone","UTC")
        # Change only the registered gold; the new source has no qualifying current M05 revision.
        with closing(sqlite3.connect(source)) as db:
            original=db.execute("SELECT gold FROM resource_oracles WHERE task='capacity-morning'").fetchone()[0]
        try:
            change("UPDATE resource_oracles SET gold=? WHERE task='capacity-morning'",(b'{}',))
            page.locator("#apply").press("Enter")
            reached("stale")
            page.locator("#refresh").press("Enter")
            reached("partial")
        finally:
            change("UPDATE resource_oracles SET gold=? WHERE task='capacity-morning'",(original,))
        page.locator("#refresh").press("Enter")
        reached("ready")
        page.locator("#search").fill("absent-context-argument")
        page.locator("#search").press("Enter")
        reached("empty")
        page.locator("#search").fill("")
        change("ALTER TABLE inspector_access RENAME TO offline_access")
        try:
            page.locator("#refresh").press("Enter")
            reached("error")
        finally:
            change("ALTER TABLE offline_access RENAME TO inspector_access")
        change("UPDATE current_sources SET enabled=0 WHERE task='capacity-morning'")
        try:
            page.locator("#refresh").press("Enter")
            reached("denied")
        finally:
            change("UPDATE current_sources SET enabled=1 WHERE task='capacity-morning'")
        page.locator("#refresh").press("Enter")
        reached("ready")
        assert "loading" in page.evaluate("window.seen")
        result=dict(states=observations+["loading"],summary=displayed,keyboard=True,locale="en",zone="UTC")
        browser.close()
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode())


if __name__=="__main__":
    main()
