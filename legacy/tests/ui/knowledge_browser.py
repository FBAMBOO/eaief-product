"""Drive named author, reviewer and publisher controls through real isolated Chromium sessions."""
from contextlib import closing
import json
import sqlite3
import sys

from playwright.sync_api import expect,sync_playwright


def main(p):
    checks=[]
    def check(name,want,actual):
        checks.append(dict(case=name,expected=want,actual=actual,passed=want==actual))
        if want!=actual:raise AssertionError(checks[-1])
    with sync_playwright() as api:
        browser=api.chromium.launch(channel="chrome",headless=True)
        contexts=[]
        pages={}
        states=set()
        def open_page(actor):
            ctx=browser.new_context(viewport={"width":1280,"height":840},accept_downloads=True)
            contexts.append(ctx)
            page=ctx.new_page();page.set_default_timeout(8000)
            def pending(route):
                states.add(page.locator("#view-state").get_attribute("data-state"))
                route.continue_()
            page.route("**/api/views/U08?**",pending)
            page.goto(f"http://127.0.0.1:{p['port']}/workspace/U08#ticket={p['tickets'][actor]}")
            expect(page.locator("#title")).to_have_text("Knowledge governance")
            page.locator('#view-state:is([data-state="ready"],[data-state="empty"],[data-state="partial"])').wait_for()
            return page
        def status(page,want):
            page.locator(f'#view-state[data-state="{want}"]').wait_for()
            states.add(page.locator("#view-state").get_attribute("data-state"))
        def select(page,k):
            page.locator(f'#list button[data-id="{k}"]').click()
            check("record selected by native ref",k,page.locator("#record-id").input_value())
        def act(page,cmd):
            page.locator("#operation").select_option(cmd["operation"])
            for field,value in cmd["parameters"].items():
                page.locator("#param-"+field).fill(value if isinstance(value,str) else json.dumps(value))
            with page.expect_response(lambda r:r.url.endswith("/api/views/U08") and r.request.method=="POST") as witness:
                page.locator("#apply").focus()
                page.keyboard.press("Enter")
            return witness.value.status,witness.value.json()
        try:
            reader=open_page("reader")
            status(reader,"empty")
            check("announced initial empty and loading",True,"loading" in states)
            for i,cmd in enumerate(p["requests"]):
                role=cmd["role"]
                if role not in pages:pages[role]=open_page(role)
                page=pages[role]
                if i>0:
                    with page.expect_response(lambda r:"/api/views/U08?" in r.url):
                        page.locator("#refresh").click()
                select(page,cmd["record_id"])
                if i==0:
                    page.locator("#locale").select_option("en")
                    page.locator("#zone").select_option("UTC")
                    check("translated refresh control","Refresh",page.locator("#refresh").inner_text())
                    with page.expect_download() as download:page.locator("#export").click()
                    check("scoped browser export","U08.csv",download.value.suggested_filename)
                if i in (1,2):
                    check("native proof ref disclosed to its own reviewer",True,json.dumps(cmd["parameters"]["proof_ref"],separators=(",",":")) in page.locator("#record").inner_text())
                if i==5:
                    stale=open_page("stale")
                    select(stale,cmd["record_id"])
                    with closing(sqlite3.connect(p["test_authority"])) as db,db:
                        db.execute("UPDATE attestations SET live=0 WHERE tenant='site_east' AND kind='approval' AND id='browser-source/approver'")
                    page.locator("#refresh").click();status(page,"partial")
                    check("partial identifies source qualification",True,"partial" in page.locator("#list").inner_text())
                    with closing(sqlite3.connect(p["test_authority"])) as db,db:
                        db.execute("UPDATE attestations SET live=1 WHERE tenant='site_east' AND kind='approval' AND id='browser-source/approver'")
                    page.locator("#refresh").click();status(page,"ready");select(page,cmd["record_id"])
                code,reply=act(page,cmd)
                check("browser "+cmd["operation"],200,code)
                if i==4:
                    check("browser native impact",{"index":"unobserved","cache":"unobserved"},reply["result"]["consumers"])
                    page.locator("#action-result",has_text="index").wait_for()
                    check("screen discloses performed impact",True,"cache" in page.locator("#action-result").inner_text())
                if i==5:
                    code,_=act(stale,cmd);check("old browser sees version conflict",409,code);status(stale,"stale")
                    denied_cmd=dict(cmd,operation="publish",parameters={"reason":"unauthorized role"})
                    page.locator("#refresh").click();status(page,"ready");select(page,cmd["record_id"])
                    code,_=act(page,denied_cmd);check("out of role denied",403,code);status(page,"denied")
                    page.locator("#search").fill("q"*241);page.locator("#refresh").click();status(page,"error")
            check("six actual status states",True,{"loading","empty","denied","stale","error","partial"}<=states)
        finally:
            for ctx in contexts:ctx.close()
            browser.close()
    print(json.dumps(checks))


if __name__=="__main__":main(json.load(sys.stdin))
