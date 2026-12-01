"""Follow the two latest native finding receipts from both published pages, on desktop and mobile."""
from pathlib import Path
import json
import sys
from datetime import datetime,timezone
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,ref,read,save,now
from system_trace_release import paths
sys.path.insert(0,str(BASE/"workbench"))
from verify import PAGES,validate_entry,file_for

def findings(browser,path,width,ledger):
    ctx=browser.new_context(offline=True,viewport={"width":width,"height":900})
    outbound=[];errors=[]
    ctx.on("request",lambda r:outbound.append(r.url) if r.url.startswith(("http:","https:","ws:","wss:")) else None)
    try:
        page=ctx.new_page();page.on("pageerror",lambda e:errors.append(str(e)));page.goto(path.as_uri())
        probe=ctx.new_page();result={}
        for node in ("W12-F11","W12-F32"):
            q=page.get_by_role("searchbox");q.fill(node.lower())
            matches=page.locator("tbody tr:visible")
            row=matches.filter(has=page.get_by_role("cell",name=node,exact=True))
            assert row.count()==1
            records=ledger["nodes"][node].get("measurements",[]);group=row.locator("details")
            assert records and group.count()==1
            group.locator("summary").click()
            seen=[]
            links=group.get_by_role("link").all();assert len(links)==len(records)
            for link,item in zip(links,records,strict=True):
                target=file_for(link.evaluate("a=>a.href"));assert ref(target)==item["review"] and item["status"] in link.inner_text()
                probe.goto(target.as_uri())
                d=json.loads(probe.locator("pre").first.inner_text())
                assert d==read(target)
                binding=d["run_binding"]
                assert binding["candidate"]==item["candidate"] and [binding["started_at"],binding["ended_at"]]==item["window"]
                assert datetime.fromisoformat(item["window"][0])<=datetime.fromisoformat(item["window"][1])
                for kind in ("registration","execution"):
                    pin=d[kind];f=ROOT/pin["path"];assert ref(f)==pin
                    probe.goto(f.as_uri());assert json.loads(probe.locator("pre").first.inner_text())==read(f)
                seen.append(dict(status=item["status"],candidate=item["candidate"],window=item["window"],review=item["review"]))
            group.locator("summary").click()
            result[node]=dict(state=ledger["nodes"][node]["state"],history=seen)
        assert not outbound and not errors
        return result
    finally:ctx.close()

def run(ver):
    current=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/current["path"]);release,pkg=paths(ver)
    assert ledger["reference_candidate"]==ref(pkg)
    out=BASE/"workbench/runs"/current["sha256"];out.mkdir(parents=True,exist_ok=True)
    pin=ref(Path(__file__).resolve()); assert PAGES[0].read_bytes()==PAGES[1].read_bytes()
    save(out/"protocol.json",dict(registered_at=now(),candidate=ref(pkg),ledger=current,entries=[ref(p) for p in PAGES],driver=pin,expected="588 DAG nodes, one search input, no external network, desktop and mobile layouts, historic and current linked receipts, raw records and original event times."))
    opening=now();profiles=[]
    with sync_playwright() as sessions:
        browser=sessions.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:
            for page in PAGES:
                for width in (1280,390):
                    m=validate_entry(browser,page,width);assert m["ledger"]==current
                    m["findings"]=findings(browser,page,width,ledger);profiles.append(m)
            version=browser.version
        finally:browser.close()
    save(out/"result.json",dict(registered=ref(out/"protocol.json"),candidate=ref(pkg),ledger=current,started_at=opening,ended_at=now(),browser=version,profiles=profiles))
if __name__=="__main__":run(sys.argv[1])

