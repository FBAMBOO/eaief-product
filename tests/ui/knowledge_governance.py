"""Use three real U08 entry points with separate native roles and independently read M13 state."""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui"),str(ROOT/"tests/sources")]
from adapters.agent.reference.demo import demo
from adapters.agent.reference.http import serve
from eaief.ui import Workspace
from knowledge_fixture import KnowledgeFixture
from seal import seal


def run(inputs,pg,browser_python,out):
    out.mkdir(parents=True,exist_ok=False)
    fixture=KnowledgeFixture(inputs,out/"knowledge")
    view=fixture.view
    workspace=Workspace({"U08":view})
    actions=("submit","verify","accept","publish","impact","revoke")
    roles=("author","verifier","business_approver","publisher","security","security")
    checks=[]
    def check(name,expected,actual):
        row=dict(case=name,expected=expected,actual=actual,passed=expected==actual)
        checks.append(row)
        if not row["passed"]:raise AssertionError(row)
    for epoch,key in enumerate(("api-source","cli-source","browser-source","selectable"),1):
        fixture.proposal(key,epoch=epoch)
    fixture.proposal("private-foreign-name","site_west")
    from eaief.ui.view_8 import row_id
    controls={}
    for (t,key,rev),(doc,_,val,app) in fixture.material.items():
        svc=fixture.native.service(inputs,"author",t)
        controls[key]=dict(id=row_id(svc._content(doc)),val=val,app=app)
    def request(key,index):
        op=actions[index]
        p={} if op=="impact" else dict(reason="Isolated governance for independent observation")
        if op in ("verify","accept"):p["proof_ref"]=controls[key]["val" if op=="verify" else "app"]
        return dict(operation=op,record_id=controls[key]["id"],revision=min(index+1,5),parameters=p)
    with TemporaryDirectory(prefix="eaief-knowledge-host-",ignore_cleanup_errors=True) as host_dir,demo(inputs,pg,Path(host_dir)/"host",views={"U08":view}) as h:
        fixture.enroll(h)
        with serve(h["host"],workspace=workspace) as endpoint,TemporaryDirectory(prefix="eaief-knowledge-cli-") as scratch:
            port=endpoint["port"]
            def api(role,path="",body=None):
                with closing(HTTPConnection("127.0.0.1",port,timeout=30)) as wire:
                    wire.request("POST" if body is not None else "GET","/api/views/U08"+path,
                                 body=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization":"Bearer "+fixture.host_tokens[role],"Content-Type":"application/json"})
                    rsp=wire.getresponse()
                    raw=rsp.read()
                    return rsp.status,raw.decode("utf-8-sig") if "text/csv" in rsp.getheader("Content-Type","") else json.loads(raw)
            def cli(role,body):
                file=Path(scratch)/"request.json";file.write_bytes(json.dumps(body).encode())
                completed=subprocess.run([sys.executable,"-I","-B",str(ROOT/"src/eaief/ui/__main__.py"),"action","--port",str(port),
                      "--view","U08","--request",str(file)],capture_output=True,
                      env=dict(os.environ,EAIEF_WORKSPACE_SESSION=fixture.host_tokens[role]),timeout=30)
                return json.loads(completed.stdout)
            check("reader has no unpublished items","empty",api("reader")[1]["state"])
            first=api("author","?limit=1")[1]
            check("scoped pagination",True,bool(first["next_cursor"]) and len(first["items"])==1)
            check("scoped export omits foreign input",False,"private-foreign-name" in api("author","?format=csv")[1])
            check("scoped search finds matching pending",["api-source"],[r["knowledge_id"] for r in api("author","?q=api-source")[1]["items"]])
            for engine,key in (("api","api-source"),("cli","cli-source")):
                before=fixture.observe(key)
                check(engine+" original",[],before)
                for i,role in enumerate(roles):
                    req=request(key,i)
                    data=api(role,body=req)[1] if engine=="api" else cli(role,req)
                    if "body" in data:data=data["body"]
                    check(engine+"/"+actions[i], "ready",data["state"])
                    if actions[i]=="impact":
                        check(engine+"/actual independent consumers",{"index":"unobserved","cache":"unobserved"},data["result"]["consumers"])
                history=fixture.observe(key)
                check(engine+"/source states",["raw","candidate","verified","accepted","active","revoked"],[r[1] for r in history])
                check(engine+"/independent native authors",["author","author","verifier","business_approver","publisher","security"],[r[2] for r in history])
                with closing(sqlite3.connect(fixture.native.state)) as native:
                    reason=native.execute("SELECT reason FROM ui_knowledge_submissions WHERE tenant='site_east' AND id=?",(key,)).fetchone()
                    check(engine+"/precommit reason",request(key,0)["parameters"]["reason"],reason[0])
            key="browser-source"
            tickets={role:workspace.ticket(fixture.host_tokens[role]) for role in set(roles)|{"reader"}}
            tickets["stale"]=workspace.ticket(fixture.host_tokens["security"])
            payload=dict(port=port,tickets=tickets,test_authority=str(fixture.native.auth),
                         requests=[dict(role=r,**request(key,i)) for i,r in enumerate(roles)])
            browser=subprocess.run([browser_python,"-I","-B",str(ROOT/"tests/ui/knowledge_browser.py")],input=json.dumps(payload).encode(),
                                   capture_output=True,timeout=90)
            if browser.returncode:raise RuntimeError(browser.stderr.decode("utf8","replace")[-3000:])
            obs=json.loads(browser.stdout)
            checks.extend(obs)
            check("browser source transitions",["raw","candidate","verified","accepted","active","revoked"],[r[1] for r in fixture.observe(key)])
            check("stale revision rejected",409,api("security",body=dict(request(key,5),revision=3))[0])
            check("cannot publish by claiming trusted state",400,api("publisher",body=dict(request(key,3),state="active"))[0])
            check("foreign name remains hidden",[],api("author","?q=private-foreign-name")[1]["items"])
            check("undisclosed proposal cannot be selected by publisher",409,api("publisher",body=request("selectable",0))[0])
            check("publisher cannot submit its visible governed record",403,api("publisher",body=dict(request(key,0),revision=6))[0])
            with closing(sqlite3.connect(fixture.native.auth)) as native,native:
                native.execute("UPDATE native_scope SET enabled=0 WHERE tenant='site_east' AND principal='author'")
            check("current revocation stops new use",[],api("author")[1]["items"])
            (out/"backend.json").write_text(json.dumps({k:fixture.observe(k) for k in ("api-source","cli-source","browser-source")},indent=2),encoding="utf8")
    (out/"checks.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in checks),encoding="utf8")
    seal(ROOT,"W11-U08",out,["src/eaief/ui/view_8/__init__.py","src/eaief/ui/view_8/inbox.sql","tests/ui/knowledge_fixture.py",
         "tests/ui/knowledge_domain.py","tests/ui/knowledge_governance.py","tests/ui/knowledge_browser.py","src/eaief/ui/__init__.py",
         "src/eaief/ui/__main__.py","src/eaief/ui/workspace.html","adapters/agent/reference/http.py","src/eaief/knowledge/__init__.py",
         "src/eaief/knowledge/invalidation/__init__.py"],"Independent role/receipt and native M13 authority, scoped catalog, CLI, loopback API and interactive browser.",
         "service/python -I -B tests/ui/knowledge_governance.py <inputs> <pg bin> <Python with Playwright> <fresh output>")


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
