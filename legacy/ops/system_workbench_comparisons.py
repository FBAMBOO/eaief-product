"""Click both pre-registered blind comparison reviews from both final offline pages and verify their linked records."""
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,read,ref,save
from system_workbench_release_qa import PAGES,file_for

def run():
    ledger_pin=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/ledger_pin["path"]);out=BASE/"workbench/runs"/ledger_pin["sha256"]
    general=out/"final-page-check.json";assert read(general)["ledger"]==ledger_pin
    assert [s["name"] for s in ledger["comparisons"]]==["option rotation blind review","two groups local weight blind evaluation"]
    pages=[ref(p) for p in PAGES];rows=[];start=now()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:
            for path in PAGES:
                for width in (390,1280):
                    ctx=browser.new_context(offline=True,viewport=dict(width=width,height=900));page=ctx.new_page();reader=ctx.new_page();external=[];errors=[]
                    ctx.on("request",lambda r:external.append(r.url) if urlsplit(r.url).scheme in ("http","https","ws","wss") else None)
                    page.on("pageerror",lambda e:errors.append(str(e)))
                    checks=[]
                    try:
                        for s in ledger["comparisons"]:
                            page.goto(path.as_uri())
                            anchor=page.get_by_role("link",name=s["name"],exact=True);assert anchor.count()==1 and anchor.is_visible()
                            label=anchor.locator("..").inner_text();first,last=s["window"];assert first+" to "+last in label
                            anchor.click();assert ref(file_for(page.url))==s["review"]
                            report=json.loads(page.locator("pre").first.inner_text());assert report==read(ROOT/s["review"]["path"])
                            docs={}
                            for attr in ("plan","measurement","replay","method"):
                                item=s[attr];file=ROOT/item["path"];assert ref(file)==item
                                reader.goto(file.as_uri());body=json.loads(reader.locator("pre").first.inner_text());assert body==read(file);docs[attr]=body
                            assert ledger["reference_candidate"]==s["candidate"]==report["candidate"]==docs["plan"]["candidate"]
                            assert docs["replay"]["assessment"]==s["review"]["sha256"] and report["registration"]==s["plan"] and s["measurement"] in report.values()
                            supported=report["improvement_supported"] if "improvement_supported" in report else report["large_advantage_supported"]
                            assert supported==s["improvement_supported"]
                            checks.append(dict(label=s["name"],review=s["review"],measurement=s["measurement"],replay=s["replay"],window=s["window"],improvement_supported=supported))
                        assert not errors and not external
                        rows.append(dict(page=ref(path),width=width,checks=checks,errors=errors,external_requests=external))
                    finally:ctx.close()
        finally:browser.close()
    assert [ref(p) for p in PAGES]==pages and read(BASE/"dispatch/current.json")["ledger"]==ledger_pin
    save(out/"final-workbench.json",dict(ledger=ledger_pin,candidate=ledger["reference_candidate"],started_at=start,ended_at=now(),browser=browser.version,
        driver=ref(Path(__file__).resolve()),general=ref(general),comparisons=rows))
    print(out/"final-workbench.json")

if __name__=="__main__":run()

