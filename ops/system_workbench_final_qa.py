"""Check both live offline entry pages and resolve each composite registration to its own execution."""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths
from system_workbench_link_labels import fmt
from system_workbench_release_qa import PAGES,file_for
SELF=Path(__file__).resolve()
def inspect(browser,path,width,ledger_pin,ledger):
    ctx=browser.new_context(offline=True,viewport={"width":width,"height":900});page=ctx.new_page();reader=ctx.new_page();external=[];errors=[]
    ctx.on("request",lambda r:external.append(r.url) if urlsplit(r.url).scheme in ("http","https","ws","wss") else None)
    page.on("pageerror",lambda err:errors.append(str(err)))
    def verify_file(pin):
        f=ROOT/pin["path"];assert ref(f)==pin;reader.goto(f.as_uri())
        d=json.loads(reader.locator("pre").first.inner_text());assert d==read(f);return d
    try:
        page.goto(path.as_uri());table=page.locator("tbody tr");keys=table.locator("td:first-child").all_text_contents()
        assert len(keys)==len(set(keys))==588 and set(keys)==ledger["nodes"].keys()
        assert page.locator("input,textarea,select,form,button,[contenteditable=true]").count()==1
        assert "CR-F2-005" in page.locator("body").inner_text()
        ledger_url=page.get_by_role("link",name="all nodes and evidence").evaluate("a=>a.href")
        assert ref(file_for(ledger_url))==ledger_pin and verify_file(ledger_pin)==ledger
        assert not ledger["decisions"] and not ledger["awaiting_materials"]
        query=page.get_by_role("searchbox")
        for term in ("W12-T05","W12-F32","W12-A10","SIGN-AC12","F5-D-LOCAL"):
            query.fill(term.lower());visible=page.locator("tbody tr:visible")
            assert term in visible.locator("td:first-child").all_text_contents()
            assert all(term.lower() in t.lower() for t in visible.all_text_contents())
        query.fill("absent-zzz-1337");assert not page.locator("tbody tr:visible").count();query.fill("")
        assert page.locator("tbody tr:visible").count()==588 and page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        urls=page.locator("a[href]").evaluate_all("xs=>xs.map(a=>a.href)");all_links={file_for(url) for url in urls}
        rows=table.evaluate_all("rs=>Object.fromEntries(rs.map(r=>[r.cells[0].textContent,[...r.querySelectorAll('details a')].map(a=>[a.textContent,a.href])]).filter(x=>x[1].length))")
        measured={k:n["measurements"] for k,n in ledger["nodes"].items() if n.get("measurements")}
        assert rows.keys()==measured.keys();nwindows=0
        for k,marks in measured.items():
            for (text,url),m in zip(rows[k],marks,strict=True):
                a,b=m["window"];assert text==f"{m['status']} · Build under evaluation {m['candidate']['sha256'][:12]} · {fmt(a)} to {fmt(b)} UTC"
                assert ref(file_for(url))==m["review"];nwindows+=1
        def historic(node):
            n=ledger["nodes"][node]
            if n.get("accepted_history"):
                h=n["accepted_history"];src=verify_file(h["ledger"])["nodes"][node];assert src["receipt"]==h["receipt"]
                assert any((ROOT/p["path"]) in all_links for p in (src["subject"],h["ledger"]))
                return verify_file(src["subject"])
            url=table.nth(keys.index(node)).get_by_role("link",name="Subject",exact=True).evaluate("a=>a.href")
            return verify_file(ref(file_for(url)))
        assert historic("F3")["owner_words"]=="acceptance sign-off" and historic("SIGN-AC10")["owner_words"]=="acceptance of agreed upon results"
        old=verify_file(historic("RUN-F3")["execution_permit"]);old_times=[old[k]["checked_at"] for k in ("start","finish")]
        assert datetime.fromisoformat(old_times[0])<=datetime.fromisoformat(old_times[1]);samples={}
        for k in ("W12-F11","W12-F32","W11-U04","W12-T05","W12-A10","W13-T03"):
            marks=measured.get(k,[])
            if not marks:continue
            row=table.nth(keys.index(k));row.locator("summary").click()
            marker=marks[-1];example=row.locator("details a").last;assert example.is_visible()
            assert ref(file_for(example.evaluate("a=>a.href")))==marker["review"]
            report=verify_file(marker["review"]);execution=verify_file(report["execution"]);registration=verify_file(report["registration"])
            bind=report["run_binding"];assert bind["candidate"]==marker["candidate"] and [bind["started_at"],bind["ended_at"]]==marker["window"]
            if report["registration"]["sha256"] not in json.dumps(execution):
                refs=bind["window_sources"];assert report["registration"] in refs and report["execution"] in refs
                seen={}
                for pin in refs:seen[pin["sha256"]]=verify_file(pin)
                linked=0
                for document in seen.values():
                    child=document.get("registration")
                    if not isinstance(child,dict):continue
                    assert child in refs and document["candidate"]==marker["candidate"]==seen[child["sha256"]]["candidate"]
                    assert seen[child["sha256"]]["registered_at"]<=document["started_at"]<=document["ended_at"]
                    linked+=1
                assert linked>=2
            assert registration.get("candidate",registration.get("execution_candidate"))==marker["candidate"]
            samples[k]=dict(review=marker["review"],status=marker["status"],window=marker["window"],candidate=marker["candidate"])
        assert not external and not errors
        return dict(entry=ref(path),width=width,rows=len(keys),links=len(urls),distinct_targets=len(all_links),time_labels=nwindows,
            sampled=samples,archived_F3_window=old_times,external_requests=external,page_errors=errors)
    finally:ctx.close()
def run(ver):
    current=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/current["path"]);_,pkg=paths(ver);assert ledger["reference_candidate"]==ref(pkg)
    out=BASE/"workbench/runs"/current["sha256"];out.mkdir(parents=True,exist_ok=True)
    initial=[ref(p) for p in PAGES];assert initial[0]["sha256"]==initial[1]["sha256"]
    start=now()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:rows=[inspect(browser,p,width,current,ledger) for p in PAGES for width in (390,1280)];version=browser.version
        finally:browser.close()
    assert [ref(p) for p in PAGES]==initial and read(BASE/"dispatch/current.json")["ledger"]==current
    save(out/"final-page-check.json",dict(candidate=ref(pkg),ledger=current,driver=ref(SELF),browser=version,started_at=start,ended_at=now(),profiles=rows))
if __name__=="__main__":run(sys.argv[1])

