"""Drive M02/M03 from all three entry points and compare native PostgreSQL and SQLite states."""
from contextlib import closing,ExitStack
import json
import os
from pathlib import Path
from runpy import run_path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from information_fixture import register_information
from eaief.ui import Workspace
from adapters.agent.reference import ReferenceHost,credential_hash
from adapters.agent.reference.http import serve
from eaief.ui.__main__ import http


def run(inputs,pg,system,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
        (out/"checks.json").write_text(json.dumps(checks,indent=2,ensure_ascii=False),"utf8")
        if actual!=expected:raise AssertionError(checks[-1])
    with TemporaryDirectory(prefix="eaief-information-",ignore_cleanup_errors=True) as temp,ExitStack() as stack:
        directory=Path(temp)
        view,ids,obs=register_information(stack,inputs,pg,directory/"information")
        ids.update(outsider="visitor",foreign="verifier")
        auth=directory/"host.sqlite"
        tokens={a:secrets.token_urlsafe(32) for a in ids}
        with closing(sqlite3.connect(auth)) as db,db:
            db.executescript((ROOT/"adapters/agent/reference/authority.sql").read_text("utf8"))
            for a,r in ids.items():
                db.execute("INSERT INTO host_sessions VALUES(?,?,?,?,1,?,1,?)",(credential_hash(tokens[a]),"site_west" if a=="foreign" else "site_east",a,r,
                           int(time())+3600,json.dumps({"views":[] if a=="outsider" else ["U03"]}).encode()))
        host=ReferenceHost(auth,None,None,None,None,None,None)
        workspace=Workspace({"U03":view})
        port=stack.enter_context(serve(host,workspace=workspace))["port"]
        env={"ticket":workspace.ticket(tokens["info-types"]),"denied":workspace.ticket(tokens["outsider"]),"token":tokens["info-types"]}
        subprocess.run([system,"-I","-B",ROOT/"tests/ui/information_browser.py",str(port),out],check=True,
            env=os.environ|{"EAIEF_INFORMATION_VISIT":json.dumps(env)})
        states=json.loads((out/"browser.json").read_bytes())
        check("six actual Chromium states",set(states)>={"loading","denied","stale","empty","partial","error"},True)
        def api(a,args=None,q=""):
            code,raw,fmt=http(port,tokens[a],"/api/views/U03"+q,args)
            return code,json.loads(raw) if "application/json" in fmt else raw.decode("utf-8-sig")
        def action(actor,record,op,args=None,revision=None,cli=False):
            if revision is None: revision=next(x["revision"] for x in api(actor)[1]["items"] if x["id"]==record)
            body=dict(operation=op,revision=revision,record_id=record,parameters=args or {})
            if cli:
                path=directory/"parameters.json";path.write_text(json.dumps(body),"utf8")
                raw=subprocess.check_output([sys.executable,"-I","-B","-X","utf8",ROOT/"src/eaief/ui/__main__.py","action","--port",str(port),
                     "--view","U03","--request",path],env=os.environ|{"EAIEF_WORKSPACE_SESSION":tokens[actor]})
                echo=json.loads(raw);return echo["status"],echo["body"]
            return api(actor,body)
        t="info-types";s="info-steward";v="info-verifier"
        code,result=action(t,"type/goal","register_type",cli=True)
        check("real registered type via CLI",[code,result.get("result",{}).get("summary",{}).get("status")],[200,"registered"])
        code,result=action(s,"proposal/business-goal","propose",cli=True)
        check("registered proposal through CLI",[code,result.get("result",{}).get("summary",{}).get("status")],[200,"assertion"])
        with closing(sqlite3.connect(obs["authority"])) as db:
            actual=db.execute("SELECT revision,status FROM type_revision WHERE tenant='site_east' ORDER BY revision").fetchall()
            fact=json.loads(db.execute("SELECT body FROM information_revision WHERE tenant='site_east' AND id='business-goal'").fetchone()[0])
        check("M02 independent stages",list(map(list,actual)),[[1,"proposed"],[2,"validated"],[3,"registered"]])
        check("native object digest matches CLI",fact["revision"],result["result"]["summary"]["revision"])
        check("unqualified register denied",action(s,"type/goal","register_type",revision=0)[0],403)
        key="relation/net-reconciliation"
        def summary(a,op,args=None):
            code,pack=action(a,key,op,args)
            if code!=200: raise AssertionError((op,code,pack))
            return pack["result"]["summary"]
        early=summary(s,"mapping",{"known_at":6,"as_of":8})
        check("valid time and knowledge time before second source",[early["status"],early["value"]],["candidate",10])
        check("new witness changes comparison",summary(s,"version_diff",{"known_at":6})["added"],1)
        check("ordinary steward cannot access evidence",action(s,key,"evidence")[0],403)
        evidence=summary(v,"evidence")
        truth=obs["observer"].execute("SELECT source_digest FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND authorized ORDER BY source_digest").fetchall()
        check("both original receipts from independent PostgreSQL",sorted(evidence["roots"]),[r[0] for r in truth])
        rev=next(x["revision"] for x in api(v)[1]["items"] if x["id"]==key)
        check("unregistered root cannot settle conflict",action(v,key,"resolve_conflict",{"root":"0"*64,"reason":"unregistered"})[0],400)
        selected=evidence["roots"][0]
        decision=summary(v,"resolve_conflict",{"root":selected,"reason":"primary contract and effective period inspected"})
        check("conflict status retained alongside adjudication",decision["source_status"],"conflict")
        with closing(sqlite3.connect(obs["decisions"])) as db:row=db.execute("SELECT root,actor FROM choices").fetchone()
        check("separate durable judgement",list(row),[selected,v])
        check("stale choice rejected",action(v,key,"resolve_conflict",{"root":selected,"reason":"changed"},revision=rev)[0],409)
        check("foreign tenant export denied",api("foreign",q="?format=csv")[0],403)
        first=api(s,q="?limit=1")[1]
        from urllib.parse import quote
        second=api(s,q="?limit=1&cursor="+quote(first["next_cursor"],safe=""))[1]
        check("pages contain distinct scoped records",first["items"][0]["id"]!=second["items"][0]["id"],True)
        with closing(sqlite3.connect(obs["authority"])) as db,db: db.execute("UPDATE explorer_grants SET evidence=0 WHERE actor=?",(v,))
        check("source evidence permission rechecked",action(v,key,"evidence")[0],403)
        check("export omits former selection",selected in api(v,q="?format=csv")[1],False)
        obs["admin"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND source_digest=%s",(selected,))
        check("source withdrawal invalidates old choice",next(x for x in api(s)[1]["items"] if x["id"]==key)["state"],"candidate")
        (out/"native.json").write_text(json.dumps(dict(stages=actual,proposal=fact["subject_ref"],db_evidence=[r[0] for r in truth],decision=row,
                earlier=early,revoked=selected),indent=2),"utf8")
    seal=run_path(str(ROOT/"tests/analytics/product.py"))["seal"]
    seal("W11-U03",out,inputs,["src/eaief/ui/view_3/__init__.py","tests/ui/information_fixture.py","tests/ui/information.py","tests/ui/information_browser.py"],
        checks,"Current M02 type/proposal and PostgreSQL M03 claims, evidence-specific grant, bitemporal diff, conflict adjudication and invalidation; Chromium, CLI and API.",
        "service/python -I -B tests/ui/information.py <verified> <pg> <system-python> <new>")

if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
