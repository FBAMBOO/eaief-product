"""Real API, CLI and browser handoffs to native M10 and M11/W03 for the two operator workspaces."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
from shutil import copyfile
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from decision_fixture import DecisionsFixture
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from eaief.ui import Workspace


def run(key,inputs,pg,browser_python,out):
    if key not in ("U06","U07"):raise ValueError(key)
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(n,a,b):
        checks.append(dict(case=n,actual=a,expected=b,passed=a==b))
        if a!=b:raise AssertionError(checks[-1])
    t="site_east";is_approval=key=="U06"
    actor,role=("approver-a","approver") if is_approval else ("operator","operator")
    with TemporaryDirectory(prefix="eaief-w11-view-",ignore_cleanup_errors=True) as scratch,demo(inputs,pg,Path(scratch)/"host") as env:
        fixture=DecisionsFixture(out,env["execution"]);view=fixture.approval if is_approval else fixture.view7
        token=secrets.token_urlsafe(28);unpriv=secrets.token_urlsafe(28)
        env["enroll"](actor,token,1,profile={"views":[key]},role=role)
        env["enroll"]("unrelated-profile",unpriv,1,profile={"views":[]},role="analyst")
        space=Workspace({key:view})
        def inspect(path,stmt,params=()):
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as reader:
                return reader.execute(stmt,params).fetchall()
        if is_approval:
            for lane in ("api","cli","browser"):
                for suffix in ("consent","decline"):fixture.approval_request(lane+"-"+suffix)
            fixture.approval_request("browser-stale")
            fixture.approval_request("foreign-designated-only","other-approver")
        else:
            for lane in ("api","cli","browser"):
                for suffix,state in (("wait","unknown_effect"),("undo","verified"),("cancel","prepared")):
                    fixture.operation(lane+"-"+suffix,state)
            fixture.operation("browser-stale","prepared");fixture.operation("browser-partial","prepared")
            fixture.f["admin"].execute("UPDATE eaief_exec.targets SET revision=2,value=10 WHERE id='browser-partial'")
        with serve(env["host"],workspace=space) as endpoint:
            port=endpoint["port"]
            def call(query="",body=None,auth=token):
                with closing(HTTPConnection("127.0.0.1",port,timeout=30)) as wire:
                    wire.request("GET" if body is None else "POST","/api/views/"+key+query,
                        body=json.dumps(body).encode() if body is not None else None,
                        headers={"Authorization":"Bearer "+auth,"Content-Type":"application/json"})
                    reply=wire.getresponse();raw=reply.read()
                    return reply.status,raw.decode("utf-8-sig") if "text/csv" in (reply.getheader("Content-Type") or "") else json.loads(raw)
            def action(lane,cmd,id):
                current=next(r for r in call()[1]["items"] if r["id"]==id)
                data=dict(record_id=id,operation=cmd,revision=current["revision"],parameters={})
                if lane=="api":return call(body=data)[1]
                path=Path(scratch)/"request.json";path.write_bytes(json.dumps(data).encode())
                result=subprocess.run([sys.executable,"-I","-B",str(ROOT/"src/eaief/ui/__main__.py"),"action","--port",str(port),
                      "--view",key,"--request",str(path)],env=dict(os.environ,EAIEF_WORKSPACE_SESSION=token),capture_output=True,check=True,timeout=40)
                response=json.loads(result.stdout);return response.get("body",response)
            check("authorized list",call()[0],200)
            check("current role restricted",call(auth=unpriv)[0],403)
            check("explicit page when filter empty",call("?q=unseen-id")[1]["state"],"empty")
            first=call("?limit=1")[1]
            check("one authorized item and next cursor",[len(first["items"]),bool(first["next_cursor"])],[1,True])
            check("second current page",call("?limit=1&cursor="+first["next_cursor"])[1]["items"][0]["id"]!=first["items"][0]["id"],True)
            check("exports contain a permitted actionable row","api-" in call("?q=api&format=csv")[1],True)
            if is_approval:check("foreign designated identity invisible in export","foreign-designated-only" in call("?format=csv")[1],False)
            actions=lambda pre:[("approve",pre+"-consent"),("revoke_approval",pre+"-consent"),("reject",pre+"-decline")] if is_approval else [
                ("reconcile_execution",pre+"-wait"),("request_compensation",pre+"-undo"),("cancel_task",pre+"-cancel")]
            for lane in ("api","cli"):
                for operation,id in actions(lane):
                    result=action(lane,operation,id);check(lane+"/"+operation,result["state"],"ready")
                    if operation=="approve":
                        check(lane+" signature accepted by independent native executor",fixture.execute_approved(id),"committed")
                    if operation=="revoke_approval":
                        check(lane+" original native authorization now revoked",fixture.execute_approved(id),"denied")
                    if operation=="request_compensation":
                        check(lane+" compensation is an independently pending intent",result["result"]["outcome"],"awaiting_separate_approval")
                    if operation=="cancel_task":
                        check(lane+" actual workflow cancellation",result["result"]["outcome"],"workflow_cancelled")
            control=dict(ticket=space.ticket(token),denied=space.ticket(unpriv),actions=actions("browser"),approval_source=str(fixture.source))
            result=subprocess.run([str(browser_python),"-I","-B",str(ROOT/"tests/ui/decision_browser.py"),str(port),key,str(out)],
                        input=json.dumps(control).encode(),capture_output=True,timeout=140)
            if result.returncode:raise RuntimeError(result.stderr.decode(errors="replace")[-3800:])
            checks.extend(json.loads((out/"browser-checks.json").read_bytes()))
            if is_approval:
                for lane in ("api","cli","browser"):
                    ordered=inspect(fixture.source,"SELECT state FROM inbox_events WHERE id=? ORDER BY seq",(lane+"-consent",))
                    check(lane+" independent decision history",[r[0] for r in ordered],["pending","approved","revoked"])
                    check(lane+" independent rejection",inspect(fixture.source,"SELECT state FROM approval_inbox WHERE id=?",(lane+"-decline",))[0][0],"rejected")
                first_id="browser-stale";before=len(inspect(fixture.source,"SELECT seq FROM inbox_events"))
                check("browser parameters cannot alter quantity",call(body=dict(record_id=first_id,revision=2,operation="approve",parameters={"quantity":8}))[0],400)
                check("no additional source decision on forged field",len(inspect(fixture.source,"SELECT seq FROM inbox_events")),before)
            else:
                for lane in ("api","cli","browser"):
                    check(lane+" pending effect preserves native accounting",fixture.recovery.status(t,lane+"-wait")["state"],"unknown_effect")
                    check(lane+" separate native workflow actually stopped",inspect(fixture.steps.path,"SELECT state FROM steps WHERE id=?",(lane+"-cancel",))[0][0],"cancelled")
                    with fixture.f["witness"]() as reader:
                        count=reader.execute("SELECT count(*) FROM eaief_exec.receipts WHERE id=%s",(lane+"-undo",)).fetchone()[0]
                        check(lane+" approval request has no compensating source effect",count,1)
                check("untrusted status payload rejected",call(body=dict(record_id="browser-stale",operation="cancel_task",revision=1,parameters={},state="verified"))[0],400)
                check("partial source remains marked",fixture.recovery.status(t,"browser-partial")["state"],"partial_effect")
            (out/"transport.json").write_text(json.dumps(endpoint["trace"],indent=2),encoding="utf8")
            for name in ("ca.pem","client.pem","server.pem"):
                copyfile(Path(scratch)/"host/mtls"/name,out/(name+".public"))
            copyfile(env["execution"]["client"]().path,out/"execution-journal.sqlite")
    (out/"checks.json").write_text(json.dumps(checks,indent=2),encoding="utf8")
    node="W11-"+key
    d=ROOT/"evidence/admission/project-development/dispatch";h=json.loads((d/"current.json").read_bytes())
    reg=json.loads((d/h["registry"]["path"]).read_bytes())["records"]
    card=next(n for n in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if n["id"]==node)
    relevant=["src/eaief/ui/view_"+("6" if is_approval else "7")+"/__init__.py","src/eaief/ui/__init__.py","src/eaief/ui/__main__.py",
              "src/eaief/ui/workspace.html","tests/ui/decision_views.py","tests/ui/decision_fixture.py","tests/ui/decision_browser.py"]
    sha=lambda f:sha256(f.read_bytes()).hexdigest()
    m=dict(node_id=node,producer_id="Codex /root/core",at=datetime.now(timezone.utc).isoformat(),assertions=len(checks),
           components={n:sha(ROOT/n) for n in relevant},upstream={k:reg[k]["subject_sha256"] for k in card["deps"]},
           inputs={n:sha(inputs/n) for n in card["detail"]["inputs"]},raw={f.relative_to(out).as_posix():sha(f) for f in out.rglob("*") if f.is_file()},
           scope="Registered bounded local backend and source-qualified session, HTML/API/CLI, real Chrome and independent native receipts.")
    (out/"manifest.json").write_text(json.dumps(m,indent=2)+"\n",encoding="utf8");print(len(checks),sha(out/"manifest.json"))


if __name__=="__main__":run(sys.argv[1],*(Path(x).resolve() for x in sys.argv[2:]))
