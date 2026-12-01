"""Exercise a live workspace from desktop and narrow Chromium clients."""
import json
import sys
from playwright.sync_api import sync_playwright
from pathlib import Path

cfg=json.load(sys.stdin)
out=Path(cfg["out"]); checks=[]
def ck(key,val,want):
    checks.append(dict(case=key,actual=val,expected=want,passed=val==want))
    if val!=want:raise AssertionError(checks[-1])

with sync_playwright() as pw:
    browser=pw.chromium.launch(headless=True,executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe")
    page=browser.new_page(viewport={"width":390,"height":840})
    base=cfg["base"]+"/workspace/"+cfg["view"]
    page.goto(base+"#ticket="+cfg["ticket"])
    state=lambda s:page.wait_for_function("s=>document.querySelector('#view-state')?.dataset.state===s",arg=s)
    state(cfg["initial"])
    page.locator("#search").fill("no-such-registered-id");page.locator("#search").press("Enter");state("empty")
    page.locator("#search").fill("");page.locator("#search").press("Enter");state(cfg["initial"])
    page.locator("#locale").select_option("en");page.locator("#zone").select_option("UTC")
    ck("narrow viewport",page.evaluate("document.documentElement.scrollWidth<=innerWidth"),True)
    ck("English language",page.locator("html").get_attribute("lang"),"en")
    for step in cfg["steps"]:
        key=step["id"];page.locator("#record-id").fill(key)
        page.locator("#operation").select_option(step["op"])
        for k,v in step.get("params",{}).items():page.locator("#param-"+k).fill(v)
        page.locator("#apply").focus()
        with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/api/views/"+cfg["view"])) as command:
            page.keyboard.press("Enter")
        ck("keyboard command "+step["op"],command.value.status,200)
        page.wait_for_function("k=>document.querySelector('#action-result').textContent.includes(k)",arg=key)
        state(step["state"])
        ck("result accessible "+step["op"],page.locator("#action-result").get_attribute("aria-live"),"polite")
    # Simulate only a slow transport on the final read; the remaining source-backed replies run normally.
    seen=[]
    def hold(route):
        seen.append(page.locator("#view-state").get_attribute("data-state"))
        route.continue_()
    page.route("**/api/views/"+cfg["view"]+"?**",hold)
    with page.expect_response(lambda r:r.url.find("/api/views/"+cfg["view"]+"?")>=0):
        page.locator("#refresh").click()
    state(cfg["final"])
    ck("loading before real transport read",seen,["loading"])
    page.unroute_all()
    page.locator("#operation").select_option(cfg["steps"][0]["op"]);page.locator("#apply").click();state(cfg["invalid"])
    ck("failed operation clears result",page.locator("#action-result").inner_text(),"")
    page.screenshot(path=str(out/"narrow.png"),full_page=True)
    page.goto(base+"#ticket="+cfg["denied"]);state("denied")
    ck("withdrawn view has no displayed rows",page.locator("#list button").count(),0)
    browser.close()
print(json.dumps(checks))
