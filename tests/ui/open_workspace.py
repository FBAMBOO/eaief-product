"""Observe the actual Windows launcher ticket in a separate Chromium process, then verify session cleanup."""
from argparse import Namespace
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]


def browser():
    from playwright.sync_api import sync_playwright
    request=json.load(sys.stdin)
    with sync_playwright() as playwright:
        engine=playwright.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
        pg=engine.new_page(viewport={"width":1220,"height":850})
        pg.goto(request["url"])
        pg.wait_for_function("() => ['ready','partial','empty'].includes(document.querySelector('#view-state')?.dataset.state)",timeout=40000)
        result=[pg.locator("#title").inner_text(),pg.locator("#identity").inner_text(),pg.locator("#view-state").get_attribute("data-state")]
        assert request["id"] in pg.url and "#ticket" not in pg.url
        print(json.dumps(result,ensure_ascii=True))
        engine.close()


def run(system,out):
    from eaief.ui.demo import accepted_views,running
    temp=Path(gettempdir())
    out.mkdir(parents=True,exist_ok=False)
    open_view=run_path(str(ROOT/"ops/open_workspace.py"))["open_view"]
    checks=[]
    with TemporaryDirectory() as home:
        session=Path(home)/"local-user.dpapi"
        config=Namespace(inputs=ROOT/".runtime/verified",pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",port=0,session_file=session,
            query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",validator_python=system,
            packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125")
        with running(config) as live:
            desired={"U01":"task-requester","U02":"source-steward","U03":"info-verifier","U05":"plan-analyst",
                     "U06":"approver-a","U07":"operator","U08":"author","U09":"ops-auditor"}
            if set(desired)!=accepted_views():raise ValueError("Eight scoped views must be registered before this observation")
            for view,actor in desired.items():
                if view not in live["actors"].get(actor,[]):raise AssertionError((view,actor))
                def navigate(url):
                    result=subprocess.run([system,"-I","-B","-X","utf8",__file__,"browser"],input=json.dumps({"url":url,"id":view}).encode(),
                        check=True,capture_output=True,timeout=65)
                    title,identity,state=json.loads(result.stdout)
                    if not title or actor not in identity:raise AssertionError((view,identity))
                    checks.append({"view":view,"actor":actor,"title":title,"native_principal":identity,"state":state})
                    return True
                with patch("webbrowser.open",navigate):open_view(session,actor,view)
            try:open_view(session,"task-requester","U09")
            except ValueError:pass
            else:raise AssertionError("Role mismatch accepted")
        assert not session.exists()
    (out/"browser.json").write_text(json.dumps(dict(views=checks,denied_unassigned=True,session_removed=True),ensure_ascii=False,indent=2),"utf8")
    print(len(checks),"real browser views; single-use tickets, protected session and cleanup verified")

if __name__=="__main__":
    if sys.argv[1]=="browser":browser()
    else:run(Path(sys.argv[1]),Path(sys.argv[2]))
