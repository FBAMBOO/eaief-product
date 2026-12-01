"""Drive each registered view in desktop Chromium through keyboard submission and real receipts."""
import json
import os
from pathlib import Path
import sys
from urllib.request import Request,urlopen

from playwright.sync_api import sync_playwright,expect


def run(port,view,out):
    origin="http://127.0.0.1:"+str(port)
    detail=json.loads(os.environ["EAIEF_UI_REVIEW_VISIT"])
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
        (out/"browser.json").write_text(json.dumps(checks,ensure_ascii=False,indent=2),"utf8")
        if actual!=expected:raise AssertionError((name,actual,expected))
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        page=browser.new_page(locale="en-US",viewport={"width":1200,"height":840})
        page.add_init_script("""window.states=[];new MutationObserver(()=>{const e=document.querySelector('#view-state');if(e)window.states.push(e.dataset.state)}).observe(document,{attributes:true,subtree:true,childList:true});""")
        page.goto(origin+"/workspace/"+view+"#ticket="+detail["ticket"])
        marker=page.locator("#view-state")
        expect(marker).to_have_attribute("data-state","partial",timeout=30000)
        check("loading and partial rendered","loading" in page.evaluate("window.states"),True)
        page.locator("#search").fill("no-such-item")
        page.locator("#search").press("Enter")
        expect(marker).to_have_attribute("data-state","empty")
        page.locator("#search").fill("")
        page.locator("#search").press("Enter")
        row="action" if view=="U05" else "run/complete"
        button=page.locator('button[data-id="'+row+'"]')
        button.focus()
        button.press("Enter")
        page.select_option("#locale","en")
        page.select_option("#zone","UTC")
        check("language is readable",page.locator("html").get_attribute("lang"),"en")
        op="propose_action" if view=="U05" else "manifest"
        page.select_option("#operation",op)
        if view=="U05": page.locator("#param-quantity").fill("4")
        def submit():
            with page.expect_response(lambda r:r.url==origin+"/api/views/"+view and r.request.method=="POST",timeout=90000) as observation:
                page.locator("#apply").focus()
                page.locator("#apply").press("Enter")
            return observation.value
        result=submit()
        check("keyboard business submission",result.status,200)
        body=result.json()["result"]["summary"]
        expected=body.get("decision",{}).get("parameters",{}).get("quantity") if view=="U05" else body.get("population")
        check("actual browser command result",expected,4 if view=="U05" else 16)
        expect(page.locator("#action-result")).to_contain_text("decision" if view=="U05" else "population")
        with page.expect_download() as dl:
            page.locator("#export").click()
        dl.value.save_as(out/"browser-export.csv")
        check("actual CSV download",row in (out/"browser-export.csv").read_text("utf-8-sig"),True)
        # Change a real backend version in another client while the current browser retains its selection.
        stale_id="action" if view=="U05" else "profile/local"
        if view=="U09":
            page.goto("about:blank")
            page.goto(origin+"/workspace/"+view+"#ticket="+detail["other_ticket"])
            page.locator('button[data-id="profile/local"]').click()
            page.select_option("#operation","health")
        def command(token,operation,record,revision,args):
            payload=dict(operation=operation,record_id=record,revision=revision,parameters=args)
            req=Request(origin+"/api/views/"+view,data=json.dumps(payload).encode(),headers={"Content-Type":"application/json","Authorization":"Bearer "+token})
            with urlopen(req,timeout=20) as resp:return json.load(resp)
        if view=="U05":
            revision=body["reference"]["revision"]+1
            command(detail["other_token"],"propose_action",stale_id,revision,{"quantity":6})
        else:
            for tok,verb in detail["transition"]:
                command(tok,verb,stale_id,1,{"application_version":"1.0"})
        check("old browser action returns conflict",submit().status,409)
        expect(marker).to_have_attribute("data-state","stale")
        page.locator("#refresh").click()
        page.wait_for_function("() => ['ready','partial'].includes(document.querySelector('#view-state').dataset.state)")
        page.locator('button[data-id="'+stale_id+'"]').click()
        page.select_option("#operation","propose_action" if view=="U05" else "health")
        if view=="U05":page.locator("#param-quantity").fill("99")
        else:page.locator("#param-json").fill('{"extra":true}')
        check("bad input exposed as actionable error",submit().status,400)
        expect(marker).to_have_attribute("data-state","error")
        page.goto("about:blank")
        page.goto(origin+"/workspace/"+view+"#ticket="+detail["denied_ticket"])
        expect(marker).to_have_attribute("data-state","denied")
        check("no private rows in denied browser",page.locator(".row").count(),0)
        browser.close()
    (out/"browser.json").write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding="utf8")

if __name__=="__main__":run(int(sys.argv[1]),sys.argv[2],Path(sys.argv[3]))
