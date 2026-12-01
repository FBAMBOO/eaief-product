"""Verify every rendered candidate identifier and UTC window against its corresponding ledger row."""
from datetime import datetime,timezone
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,ref,read,save,now
from system_trace_release import paths
sys.path.insert(0,str(BASE/"workbench"))
from verify import PAGES,file_for

def fmt(iso):return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def run(ver):
    c=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/c["path"]);_,pkg=paths(ver);assert ledger["reference_candidate"]==ref(pkg)
    out=BASE/"workbench/runs"/c["sha256"];out.mkdir(parents=True,exist_ok=True)
    wanted={n:item["measurements"] for n,item in ledger["nodes"].items() if item.get("measurements")}
    start=now();profiles=[]
    with sync_playwright() as tool:
        browser=tool.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:
            for path in PAGES:
                for width in (390,1280):
                    ctx=browser.new_context(offline=True,viewport={"width":width,"height":900});page=ctx.new_page()
                    try:
                        page.goto(path.as_uri());body=page.locator("tbody tr")
                        rows=body.evaluate_all("rs => Object.fromEntries(rs.map(r => [r.cells[0].textContent,[...r.querySelectorAll('details a')].map(a=>[a.textContent,a.href])]).filter(x=>x[1].length))")
                        assert rows.keys()==wanted.keys()
                        count=0
                        for key,links in rows.items():
                            for (label,url),m in zip(links,wanted[key],strict=True):
                                begin,end=m["window"]
                                expected=f"{m['status']} · Build under evaluation {m['candidate']['sha256'][:12]} · {fmt(begin)} to {fmt(end)} UTC"
                                assert label==expected and ref(file_for(url))==m["review"],(key,label,expected)
                                count+=1
                        opened={}
                        for node in ("W12-F11","W12-F32"):
                            page.get_by_role("searchbox").fill(node.lower());row=body.filter(has=page.get_by_role("cell",name=node,exact=True))
                            row.locator("summary").click();links=row.locator("details a");assert all(a.is_visible() for a in links.all())
                            opened[node]=links.all_inner_texts()
                        profiles.append(dict(entry=ref(path),width=width,nodes=len(rows),windows=count,visible_examples=opened))
                    finally:ctx.close()
        finally:browser.close()
    save(out/"rendered-utc.json",dict(ledger=c,candidate=ref(pkg),driver=ref(Path(__file__).resolve()),started_at=start,ended_at=now(),profiles=profiles))
if __name__=="__main__":run(sys.argv[1])

