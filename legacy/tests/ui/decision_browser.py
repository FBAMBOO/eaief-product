"""Exercise decision workspace controls in a real headless desktop browser."""
import json
import os
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright


def run(port,view,output):
    data=json.load(sys.stdin);base="http://127.0.0.1:"+port;checks=[]
    def check(case,actual,expected):
        checks.append(dict(case=case,actual=actual,expected=expected,passed=actual==expected))
        if expected!=actual:raise AssertionError(checks[-1])
    with sync_playwright() as pw,pw.chromium.launch(executable_path=str(Path(os.environ["ProgramFiles"])/"Google/Chrome/Application/chrome.exe"),headless=True) as browser:
        p=browser.new_page();p.set_default_timeout(20000)
        p.add_init_script("""document.addEventListener('DOMContentLoaded',()=>{
         const el=document.querySelector('#view-state');if(!el)return;
         window.readStates=[el.dataset.state];new MutationObserver(()=>window.readStates.push(el.dataset.state)).observe(el,{attributes:true,attributeFilter:['data-state']});
        })""")
        p.goto(base+"/workspace/"+view+"#ticket="+data["ticket"])
        st=p.locator("#view-state");p.wait_for_selector("#view-state[data-state=ready]")
        check("browser loading feedback","loading" in p.evaluate("window.readStates"),True)
        p.locator("#locale").select_option("en");p.locator("#zone").select_option("UTC")
        check("English and UTC presentation",p.locator("html").get_attribute("lang"),"en")
        p.locator("#search").fill("missing-permitted-item");p.locator("#search").press("Enter")
        p.wait_for_selector("#view-state[data-state=empty]");check("empty text feedback",bool(st.inner_text()),True)
        p.locator("#search").fill("");p.locator("#search").press("Enter");p.wait_for_selector("#view-state[data-state=ready]")
        for action,key in data["actions"]:
            # Select by the exact native ID even if its compensating record was also created.
            p.locator("button.row[data-id='"+key+"']").press("Enter")
            p.locator("#operation").select_option(action)
            with p.expect_response(lambda r:r.request.method=="POST" and ("/api/views/"+view) in r.url) as received:
                p.locator("#apply").press("Enter")
            obj=received.value.json()
            check("browser-qualified "+action,obj.get("state"),"ready")
            p.wait_for_selector("#view-state[data-state=ready]")
        p.locator("#search").fill("browser");p.locator("#search").press("Enter");p.wait_for_timeout(160)
        with p.expect_download() as download:p.locator("#export").press("Enter")
        download.value.save_as(output/"browser-export.csv")
        check("visible keyboard export",view in download.value.suggested_filename,True)
        stale="browser-stale"
        p.locator("button.row[data-id='"+stale+"']").press("Enter")
        op="reject" if view=="U06" else "reconcile_execution"
        p.locator("#operation").select_option(op)
        current=p.evaluate("rows.find(x=>x.id==='browser-stale').revision")
        other=p.request.post(base+"/api/views/"+view,headers={"Authorization":"Bearer "+p.evaluate("sessionStorage.getItem('eaief-session')")},
              data=dict(operation=op,record_id=stale,revision=current,parameters={}))
        check("independent session changed selected revision",other.status,200)
        p.locator("#apply").press("Enter");p.wait_for_selector("#view-state[data-state=stale]")
        check("action reloads from genuine revision conflict",bool(st.inner_text()),True)
        p.route("**/api/views/"+view+"?**",lambda route:route.abort())
        p.locator("#refresh").press("Enter");p.wait_for_selector("#view-state[data-state=error]")
        check("transport interruption shown as error",bool(st.inner_text()),True)
        p.unroute_all()
        if view=="U06":
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(data["approval_source"])) as native:
                native.execute("BEGIN EXCLUSIVE")
                p.locator("#refresh").press("Enter");p.wait_for_selector("#view-state[data-state=partial]")
        else:
            p.locator("#refresh").press("Enter");p.wait_for_selector("#view-state[data-state=ready]")
            p.locator("button.row[data-id='browser-partial']").press("Enter");p.locator("#operation").select_option("reconcile_execution")
            p.locator("#apply").press("Enter");p.wait_for_selector("#view-state[data-state=partial]")
        check("dependent source prevents complete result",bool(st.inner_text()),True)
        # Supply a fresh unauthorized session and use the application's own read path.
        d=browser.new_page()
        d.goto(base+"/workspace/"+view+"#ticket="+data["denied"])
        d.wait_for_selector("#view-state[data-state=denied]")
        check("unauthorized page has accessible denial",bool(d.locator("#view-state").inner_text()),True)
        (output/"browser-checks.json").write_text(json.dumps(checks,indent=2)+"\n")
if __name__=="__main__":run(sys.argv[1],sys.argv[2],Path(sys.argv[3]))

