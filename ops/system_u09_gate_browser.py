"""Observe query strings from the normal U09 list refresh in the browser parity workload."""
from pathlib import Path
import json
import sys
from urllib.parse import urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_u09_permissions as harness
from system_source_acceptance import save

def visit(port,out):
    from playwright.sync_api import sync_playwright,expect
    tickets=json.load(sys.stdin);origin=f"http://127.0.0.1:{port}";results={}
    def native(response,method):return urlsplit(response.url).path=="/api/views/U09" and response.request.method==method
    with sync_playwright() as pw:
        chrome=pw.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:
            for role in ("empty","ordinary"):
                ctx=chrome.new_context();page=ctx.new_page()
                with page.expect_response(lambda r:native(r,"GET"),timeout=40000) as first:
                    page.goto(origin+"/workspace/U09#ticket="+tickets[role])
                res=first.value;assert res.status==200
                if role=="empty":
                    mark=page.locator("#view-state");expect(mark).to_have_attribute("data-state","empty")
                    assert res.json()["items"]==[] and not page.locator("#list button").count()
                    results[role]=dict(status=res.status,rows=[],state=mark.get_attribute("data-state"),path=urlsplit(res.url).path)
                else:
                    page.locator('button[data-id="profile/local"]').click()
                    choice=page.locator("#operation");options=choice.locator("option").evaluate_all("xs=>xs.map(x=>x.value)")
                    assert "set_status" not in options and "config_activate" in options
                    choice.select_option("config_activate");page.locator("#param-application_version").fill("1.0")
                    with page.expect_response(lambda r:native(r,"POST"),timeout=30000) as rejection:page.locator("#apply").click()
                    response=rejection.value;assert response.status==403
                    results[role]=dict(status=response.status,raw=response.json(),options=options,request=response.request.post_data_json)
                page.screenshot(path=str(out/(role+".png")));ctx.close()
        finally:chrome.close()
    save(out/"browser.json",results)
if __name__=="__main__":
    harness.SELF=Path(__file__).resolve()
    if sys.argv[1]=="browser":visit(int(sys.argv[2]),Path(sys.argv[3]))
    elif sys.argv[1]=="worker":harness.execute(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:harness.run(*sys.argv[1:])

