"""Keyboard registration in Chromium with an actual independent source mutation."""
import json
import os
from pathlib import Path
import sys
from urllib.request import Request,urlopen
from playwright.sync_api import sync_playwright,expect


def run(port,out):
    access=json.loads(os.environ["EAIEF_INFORMATION_VISIT"])
    origin="http://127.0.0.1:"+port
    checks=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        page=browser.new_page(viewport={"width":880,"height":900})
        page.add_init_script("window.seen=[];new MutationObserver(()=>{let e=document.querySelector('#view-state');if(e)window.seen.push(e.dataset.state)}).observe(document,{attributes:true,childList:true,subtree:true})")
        page.goto(origin+"/workspace/U03#ticket="+access["ticket"])
        marker=page.locator("#view-state")
        def state(name):
            expect(marker).to_have_attribute("data-state",name,timeout=20000)
            checks.append(name)
        state("partial")
        assert "loading" in page.evaluate("window.seen")
        checks.append("loading")
        page.locator("#search").fill("unknown-record")
        page.locator("#search").press("Enter")
        state("empty")
        page.locator("#search").fill("")
        page.locator("#search").press("Enter")
        state("partial")
        target=page.locator('[data-id="type/goal"]')
        target.focus();target.press("Enter")
        page.select_option("#operation","register_type")
        page.select_option("#locale","en")
        page.select_option("#zone","UTC")
        page.locator("#apply").focus();page.locator("#apply").press("Enter")
        expect(page.locator("#action-result")).to_contain_text("proposed")
        checks.append("keyboard actual proposed registration")
        with page.expect_download() as event:page.locator("#export").click()
        event.value.save_as(out/"browser-export.csv")
        assert "type/goal" in (out/"browser-export.csv").read_text("utf-8-sig")
        target.click()
        body={"operation":"register_type","record_id":"type/goal","revision":2,"parameters":{}}
        with urlopen(Request(origin+"/api/views/U03",data=json.dumps(body).encode(),headers={"Authorization":"Bearer "+access["token"],"Content-Type":"application/json"})) as resp:
            assert json.load(resp)["result"]["summary"]["status"]=="validated"
        page.locator("#apply").click()
        state("stale")
        page.locator("#refresh").click()
        state("partial")
        target.click()
        page.locator("#param-json").fill('{"status":"registered"}')
        page.locator("#apply").click()
        state("error")
        page.goto("about:blank")
        page.goto(origin+"/workspace/U03#ticket="+access["denied"])
        state("denied")
        assert page.locator(".row").count()==0
        browser.close()
    (out/"browser.json").write_text(json.dumps(checks,indent=2),"utf8")

if __name__=="__main__":run(sys.argv[1],Path(sys.argv[2]))
