"""Drive the nine synthetic UI surfaces, real CLI child and independent API reader."""
from contextlib import closing, ExitStack
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Thread
from wsgiref.simple_server import make_server, WSGIRequestHandler
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from views import OPERATIONS, VIEWS, ViewFixture


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def main(inputs, evidence, chrome):
    app = ViewFixture(inputs)
    with ExitStack() as stack:
        stack.callback(app.fixture.doCleanups)
        host = stack.enter_context(make_server("127.0.0.1",0,app,handler_class=Quiet))
        thread = Thread(target=host.serve_forever)
        thread.start()
        stack.callback(thread.join)
        stack.callback(host.shutdown)
        browser = stack.enter_context(sync_playwright()).chromium.launch(executable_path=str(chrome),headless=True)
        stack.callback(browser.close)
        for node, (title, command, role, fields) in VIEWS.items():
            ctx = browser.new_context(locale="en-US", timezone_id="Asia/Shanghai", viewport={"width":390, "height":844},
                                      extra_http_headers={"Authorization":"Bearer sim:"+role})
            out = evidence / ("X-SCOPE-W11-"+node) / "attempt-003"
            out.mkdir(parents=True,exist_ok=False)
            rows = []
            def check(name, actual, expected):
                rows.append(dict(case=name, actual=actual, expected=expected, passed=actual==expected))
                if actual != expected:
                    raise AssertionError((node,name,actual,expected))
            def api(method="GET", payload=None, subject=role, query="", tenant="sim"):
                with closing(http.client.HTTPConnection("127.0.0.1", host.server_port,timeout=4)) as net:
                    net.request(method, "/api/"+node+query, json.dumps(payload).encode() if payload else None,
                                {"Authorization":"Bearer "+tenant+":"+subject})
                    res = net.getresponse()
                    return res.status, json.load(res)
            def cli(*extra, actor=role):
                raw = subprocess.check_output([sys.executable,"-I","-B","-X","utf8",HERE/"views.py",
                                               str(host.server_port),node,actor,*extra])
                return json.loads(raw)
            page = ctx.new_page()
            page_errors = []
            page.on("pageerror",lambda exc: page_errors.append(str(exc)))
            def wait(state):
                page.locator('#state[data-state="'+state+'"]').wait_for(timeout=4000)
                check("browser-"+state,page.locator("#state").get_attribute("data-state"),state)
            try:
                page.goto(f"http://127.0.0.1:{host.server_port}/view/{node}",wait_until="domcontentloaded")
                wait("ready")
                signed_role = role + "-user"
                initial = api()[1]
                check("same-view-api-and-cli",cli(),[200,initial])
                check("allowlisted-projection",set(initial["items"][0])=={"id",*fields},True)
                check("view-values-visible",all(str(v) in page.locator("#results").inner_text() for v in initial["items"][0].values()),True)
                check("filtered-denial",api(subject="guest",query="?q=synthetic&export=1"),(403,{"state":"denied"}))
                check("pagination",api(query="?cursor="+initial["next_cursor"])[1]["items"],[])
                count_before = sqlite3.connect(app.fixture.path)
                with closing(count_before):
                    start_rows = count_before.execute("select count(*) from operation").fetchone()[0]
                page.locator("#q").fill("no-such-record")
                page.locator("#find").click()
                wait("empty")
                page.locator("#q").fill("")
                app.revoked.add(node)
                page.locator("#refresh").click()
                wait("denied")
                app.revoked.remove(node)
                app.unavailable.add(node)
                page.locator("#refresh").click()
                wait("error")
                app.unavailable.remove(node)
                app.partial.add(node)
                page.locator("#refresh").click()
                wait("partial")
                check("partial-cannot-dispatch",page.locator("#submit").is_disabled(),True)
                app.partial.remove(node)
                # Observe loading in the actual page while a fresh HTTP request is pending.
                page.evaluate("window.seenStates=[]; new MutationObserver(()=>window.seenStates.push(document.querySelector('#state').dataset.state)).observe(document.querySelector('#state'),{attributes:true})")
                page.locator("#refresh").click()
                wait("ready")
                check("browser-loading","loading" in page.evaluate("window.seenStates"),True)
                app.generation["sim",node] += 1
                page.locator("#submit").click()
                wait("stale")
                page.locator("#refresh").click()
                wait("ready")
                check("keyboard-target",page.locator("#submit").evaluate("(e)=>{e.focus();return document.activeElement===e}"),True)
                page.keyboard.press("Enter")
                wait("accepted")
                ui_id = page.locator("#results").inner_text()
                status, cli_response = cli("--revision",str(app.generation["sim",node]),"--command-key","cli-"+node)
                check("cli-command-status",status,202)
                status, api_response = api("POST",dict(operation=command,version=app.generation["sim",node],key="api-"+node))
                check("api-command-status",status,202)
                made = {ui_id,cli_response["operation"]["operation_id"],api_response["operation"]["operation_id"]}
                # Separate SQLite connection, querying the P01 authority and outbox directly.
                with closing(sqlite3.connect(app.fixture.path)) as db:
                    records = [(p,n,json.loads(body)["operation_id"]) for p,n,body in db.execute("select principal,name,response from operation")]
                    check("matching-three-authority-rows",sum(p==signed_role and n==command and op in made for p,n,op in records),3)
                    check("only-three-new-admissions",len(records)-start_rows,3)
                    check("outbox-with-same-ids",sum(op in made for op, in db.execute("select id from outbox")),3)
                check("fixed-fields-server-owned",api("POST",dict(operation=command,version=app.generation["sim",node],key="forbidden",trusted_state="fake"))[0],422)
                check("cross-tenant-search",api(tenant="second",query="?q="+node+"-1&export=1")[1]["items"],[])
                check("separate-tenant-generation",api(tenant="second")[1]["version"],1)
                invalid_version=app.generation["sim",node]
                for bad in (True,1.0,str(invalid_version),None,0):
                    check("illegal-version-"+type(bad).__name__,api("POST",dict(operation=command,version=bad,key="bad"))[0],422)
                for key in ("operation","key"):
                    for bad in (None,"",True,[]):
                        msg=dict(operation=command,version=invalid_version,key="safe")
                        msg[key]=bad
                        check("illegal-"+key+"-"+type(bad).__name__,api("POST",msg)[0],422)
                with closing(http.client.HTTPConnection("127.0.0.1",host.server_port)) as net:
                    net.request("POST","/api/"+node,b"{",{"Authorization":"Bearer sim:"+role})
                    resp=net.getresponse()
                    check("invalid-json",[resp.status,json.load(resp)],[400,{"state":"error"}])
                check("invalid-inputs-mutate-nothing",app.generation["sim",node],invalid_version)
                for op, actor in OPERATIONS[node].items():
                    if op == command:
                        continue
                    ctx.set_extra_http_headers({"Authorization":"Bearer sim:"+actor})
                    page.locator("#refresh").click()
                    wait("ready")
                    page.locator("#operation").select_option(op)
                    page.locator("#submit").click()
                    wait("accepted")
                    from_ui = page.locator("#results").inner_text()
                    cs, cr = cli("--revision",str(app.generation["sim",node]),"--command-key","cli-"+node+op,"--operation",op,actor=actor)
                    aps, ar = api("POST",dict(operation=op,version=app.generation["sim",node],key="api-"+node+op),subject=actor)
                    check(op+"/statuses",[cs,aps],[202,202])
                    current_ids={from_ui,cr["operation"]["operation_id"],ar["operation"]["operation_id"]}
                    with closing(sqlite3.connect(app.fixture.path)) as db:
                        ids={json.loads(x[0])["operation_id"] for x in db.execute("select response from operation where principal=? and name=?", (actor+"-user",op))}
                        check(op+"/three-authority-receipts",len(ids & current_ids),3)
                check("no-hidden-field-in-browser","SIM-MUST-NEVER-APPEAR" in page.content(),False)
                check("mobile-overflow",page.evaluate("document.documentElement.scrollWidth>innerWidth"),False)
                check("browser-errors",page_errors,[])
            finally:
                ctx.close()
                (out/"observations.jsonl").write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in rows),encoding="utf8")
            case=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]=="X-SCOPE-W11-"+node)
            summary=dict(node=case["id"],card=case["detail"],tested_operations=OPERATIONS[node],view=title,subject=role,
                         raw_checks=len(rows),passed=sum(r["passed"] for r in rows),browser=browser.version,
                         six_states=["loading","empty","denied","stale","error","partial"],
                         bytes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (HERE/"views.py",HERE/"view.html",Path(__file__),out/"observations.jsonl")},
                         coverage_limit="Synthetic bounded slice. Other view actions and integration with live module authorities remain unverified. No formal card or site acceptance.")
            (out/"manifest.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
            print(node,len(rows),flush=True)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
