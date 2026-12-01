"""Observe an empty authorized U09 inventory and ordinary role refusal at all three native entry points."""
from contextlib import closing
from pathlib import Path
import json
import os
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
def visit(port,out):
    from playwright.sync_api import sync_playwright,expect
    auth=json.load(sys.stdin);codes={};origin=f"http://127.0.0.1:{port}"
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome",args=["--disable-background-networking"])
        try:
            for name in ("empty","ordinary"):
                ctx=browser.new_context();page=ctx.new_page()
                with page.expect_response(lambda r:r.url.endswith("/api/views/U09") and r.request.method=="GET",timeout=30000) as got:
                    page.goto(origin+"/workspace/U09#ticket="+auth[name])
                res=got.value;assert res.status==200;marker=page.locator("#view-state")
                if name=="empty":
                    expect(marker).to_have_attribute("data-state","empty");assert page.locator("#list button").count()==0
                    assert res.json()["items"]==[]
                    codes[name]=dict(status=res.status,rows=[],state=marker.get_attribute("data-state"))
                else:
                    row=page.locator('button[data-id="profile/local"]');row.click()
                    selector=page.locator("#operation")
                    options=selector.locator("option").evaluate_all("xs=>xs.map(x=>x.value)")
                    assert "set_status" not in options and "config_activate" in options
                    selector.select_option("config_activate");page.locator("#param-application_version").fill("1.0")
                    with page.expect_response(lambda r:r.url.endswith("/api/views/U09") and r.request.method=="POST",timeout=30000) as result:
                        page.locator("#apply").click()
                    reply=result.value;assert reply.status==403
                    codes[name]=dict(status=reply.status,raw=reply.json(),options=options,request=reply.request.post_data_json)
                page.screenshot(path=str(out/(name+".png")));ctx.close()
        finally:browser.close()
    save(out/"browser.json",codes)
def execute(home,out,desktop):
    sys.path[:0]=[str(home),str(home/"src")]
    from eaief.ui import Workspace
    from eaief.ui.__main__ import http
    from eaief.ui.view_9 import EvaluationOps
    from adapters.agent.reference import ReferenceHost,credential_hash
    from adapters.agent.reference.http import serve
    from ops.deploy.manager import Deployments,initialize,digest
    tenant="SIM-X";sessions=home/"private-sessions.sqlite";authority=home/"private-operations.sqlite"
    initialize(authority);key=secrets.token_urlsafe(32);secret={k:secrets.token_urlsafe(32) for k in ("empty","ordinary")}
    with closing(sqlite3.connect(sessions)) as db,db:
        db.executescript((home/"adapters/agent/reference/authority.sql").read_text("utf8"))
        for who,v in secret.items():
            db.execute("INSERT INTO host_sessions VALUES(?,?,?,?,1,?,1,?)",(credential_hash(v),tenant,who,"auditor",int(time())+600,json.dumps({"views":["U09"]}).encode()))
    with closing(sqlite3.connect(authority)) as db,db:
        db.execute("INSERT INTO live(tenant,profile) VALUES(?,?)",(tenant,"local"))
        db.execute("INSERT INTO authority VALUES(?,?,?,?,?,?,1)",(digest(key.encode()),tenant,"local","auditor","ordinary",time()+600))
    port=Deployments(authority,tenant,secrets.token_bytes(32))
    def resolve(p):
        if p["tenant"]!=tenant or p["role"]!="auditor" or p["actor"] not in secret:raise PermissionError("Unavailable scope")
        with closing(sqlite3.connect(authority)) as db:
            scopes=db.execute("select profile from authority where tenant=? and actor=? and enabled=1 and expires>?",(tenant,p["actor"],time())).fetchall()
        return dict(runs={},profiles={pr:(port,{"health":key}) for (pr,) in scopes})
    def snapshot():
        with closing(sqlite3.connect(authority)) as db:
            return {t:db.execute("select * from "+t+" order by rowid").fetchall() for t in ("live","history","stages","requests","recovery")}
    host=ReferenceHost(sessions,None,None,None,None,None,None)
    w=Workspace({"U09":EvaluationOps(resolve)});before=snapshot();observed={}
    with serve(host,workspace=w) as server:
        number=server["port"];route="/api/views/U09"
        def api(k,payload=None):
            st,raw,_=http(number,secret[k],route,payload);return {"status":st,"body":json.loads(raw)}
        def cli(k,payload=None):
            cmd=[sys.executable,"-I","-B","-X","utf8",home/"src/eaief/ui/__main__.py","action" if payload else "query","--view","U09","--port",str(number)]
            if payload:
                f=home/"request.json";f.write_text(json.dumps(payload),"utf8");cmd+=["--request",f]
            result=subprocess.run(cmd,env={**os.environ,"EAIEF_WORKSPACE_SESSION":secret[k]},capture_output=True,timeout=40)
            return json.loads(result.stdout)
        for name,call in (("api",api),("cli",cli)):
            empty=call("empty");assert empty["status"]==200 and empty["body"]["items"]==[]
            current=call("ordinary");entry,=current["body"]["items"];assert entry["id"]=="profile/local"
            action=dict(record_id=entry["id"],revision=entry["revision"],operation="config_activate",parameters={"application_version":"1.0"})
            invalid={**action,"operation":"set_status","parameters":{"state":"active"}}
            denied=call("ordinary",action);unknown=call("ordinary",invalid);assert denied["status"]==403 and unknown["status"]==400
            observed[name]=dict(empty=empty,ordinary=current,denied=denied,undeclared=unknown)
        br=subprocess.run([desktop,"-B","-I","-X","utf8",SELF,"browser",str(number),out],cwd=ROOT,
            input=json.dumps({k:w.ticket(v) for k,v in secret.items()}).encode(),capture_output=True,timeout=100)
        (out/"browser.log").write_bytes(br.stdout+br.stderr);assert br.returncode==0
    after=snapshot();assert before==after
    save(out/"channels.json",observed);save(out/"persistent.json",dict(before=before,after=after,roles=dict(empty="auditor without assigned profiles",ordinary="auditor with health only")))
def run(ver,tag):
    dest,pkg=paths(ver);out=dest/"u09-permissions"/tag;out.mkdir(parents=True)
    save(out/"protocol.json",dict(registered_at=now(),node="W11-U09",candidate=ref(pkg),driver=ref(SELF),
        expected="Distinct logged-in U09 auditor with zero assigned runs/profiles receives HTTP 200 and no rows through HTTP, CLI and browser. Auditor with read-only scope attempts normal trusted configuration activation through all three channels and receives refusal. Unsupported raw state actions rejected in CLI/API and absent from UI. Native status/history/staging/idempotency/restore tables unchanged."))
    begin=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="u09perm-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        p=subprocess.run([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,out,sys.executable],capture_output=True,cwd=ROOT,timeout=230)
        (out/"worker.log").write_bytes(p.stdout+p.stderr)
    save(out/"execution.json",dict(registration=ref(out/"protocol.json"),candidate=ref(pkg),started_at=begin,ended_at=now(),exit=p.returncode,raw=[ref(f) for f in sorted(out.iterdir()) if f.is_file()]))
    assert not p.returncode
if __name__=="__main__":
    if sys.argv[1]=="browser":visit(int(sys.argv[2]),Path(sys.argv[3]))
    elif sys.argv[1]=="worker":execute(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:run(*sys.argv[1:])

