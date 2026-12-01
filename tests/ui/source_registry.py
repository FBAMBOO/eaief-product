"""Qualify the registered-source UI against a separate current PostgreSQL role and three real native media."""
from contextlib import ExitStack,closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from source_registry_fixture import register_sources
from task_workspace import http,seal,write,Workspace,demo,serve

def run(inputs,pg,py,out):
    out.mkdir(parents=True,exist_ok=False);checks=[]
    def ck(k,a,b):
        checks.append(dict(case=k,actual=a,expected=b,passed=a==b))
        if a!=b:raise AssertionError(checks[-1])
    with ExitStack() as stack:
        temp=Path(stack.enter_context(TemporaryDirectory(prefix="eaief-u02-",ignore_cleanup_errors=True)))
        env=stack.enter_context(demo(inputs,pg,temp/"host"))
        view,people,source=register_sources(stack,inputs,pg,temp/"sources")
        space=Workspace({"U02":view});role=next(iter(people))
        tokens={a:secrets.token_urlsafe(24) for a in (role,"other","unmapped")}
        for actor,t in tokens.items():env["enroll"](actor,t,1,{"views":[] if actor=="unmapped" else ["U02"]},role="source_admin")
        srv=stack.enter_context(serve(env["host"],workspace=space));port=srv["port"];t=tokens[role]
        def call(q="",b=None,tok=t):
            c,r,typ=http(port,tok,"/api/views/U02"+q,b)
            return c,r.decode("utf-8-sig") if typ.startswith("text/csv") else json.loads(r)
        def cmd(k,op,rev,p=None):return dict(record_id=k,operation=op,revision=rev,parameters=p or {})
        def cli(b):
            f=temp/"req.json";write(f,b)
            p=subprocess.run([sys.executable,"-I","-B",ROOT/"src/eaief/ui/__main__.py","action","--port",str(port),"--view","U02","--request",f],capture_output=True,env=dict(os.environ,EAIEF_WORKSPACE_SESSION=t),check=True)
            return json.loads(p.stdout)["body"]
        def native(k):
            db=source["observer"]
            return list(db.execute("""SELECT b.state,b.revision,s.active,b.cursor_value,b.deleted FROM eaief_source_workspace.bindings b
                  JOIN eaief_store.tenant_source s USING(tenant,source_key) WHERE b.tenant='site_east' AND b.source_key=%s""",(k,)).fetchone())
        def result_id(k,op):return dict(id=k,op=op,params={},state="partial" if op in ("register","probe") else "ready")
        ops=["register","probe","refresh","suspend","revoke"]
        ck("isolated source admin visible",len(call()[1]["items"]),3)
        ck("filtered private source search",call("?q=file",tok=tokens["other"])[0],403)
        ck("no hidden source CSV",call("?format=csv",tok=tokens["unmapped"])[0],403)
        ck("pagination adjacent native source",call("?limit=1&cursor="+call("?limit=1")[1]["next_cursor"])[1]["items"][0]["id"],"file")
        observed={}
        for lane,k in (("api","sql"),("cli","file")):
            history=[]
            for op,rev in zip(ops,[1,2,2,3,4]):
                before=native(k)
                response=call(b=cmd(k,op,rev))[1] if lane=="api" else cli(cmd(k,op,rev))
                ck(lane+"/"+op+" response",response["state"],"ready")
                after=native(k);history.append(after)
                if op=="probe":
                    ck(lane+" probe no source or status write",after,before)
                    ck(lane+" observed real native feed",response["result"]["pending"],3)
                if op=="refresh":ck(lane+" real deletion/checkpoint",after[-2:],[3,1])
                if op=="suspend":
                    with closing(source["ports"][k]()) as s:
                        try:s.snapshot();denied=False
                        except (PermissionError,ValueError):denied=True
                    ck(lane+" normal W04 port denied after suspension",denied,True)
            ck(lane+" actual state history",[x[0] for x in history],["active","active","active","suspended","revoked"])
            observed[k]=history
        ck("forged credential material rejected",call(b=cmd("api","register",1,{"credential":"untrusted"}))[0],400)
        ck("stale CAS rejected",call(b=cmd("api","register",7))[0],409)
        ck("external source key not visible",call(b=cmd("foreign","register",0))[0],403)
        cfg=dict(view="U02",base=f"http://127.0.0.1:{port}",ticket=space.ticket(t),denied=space.ticket(tokens["unmapped"]),out=str(out),
                  initial="ready",final="ready",invalid="stale",steps=[result_id("api",op) for op in ops])
        bp=subprocess.run([py,"-I","-B",str(ROOT/"tests/ui/workspace_lanes_browser.py")],input=json.dumps(cfg).encode(),capture_output=True,timeout=140)
        if bp.returncode:raise RuntimeError(bp.stderr.decode(errors="replace")[-2600:])
        checks.extend(json.loads(bp.stdout))
        ck("browser actually revoked native source",native("api"),["revoked",5,False,3,1])
        ck("source JSON and CSV contain reference only",all(source["native"]["token"] not in str(x) for x in (call(),call("?format=csv"))),True)
        for k,factory in source["ports"].items():
            with closing(sqlite3.connect((source["directory"]/(k+"-projection.sqlite")).as_uri()+"?mode=ro",uri=True)) as ob:
                ck(k+" adjudicated data",ob.execute("SELECT id,state FROM objects ORDER BY id").fetchall(),[("old","deleted"),("visible","active")])
        write(out/"native.json",dict(native=observed,api=native("api")));write(out/"wire.json",srv["trace"])
    seal(inputs,out,"U02",checks,["src/eaief/ui/view_2/__init__.py","src/eaief/ui/view_2/authority.sql","tests/ui/source_registry_fixture.py","tests/ui/source_registry.py",
                            "tests/ui/workspace_lanes_browser.py","tests/ui/task_workspace.py"])

if __name__=="__main__":run(*(Path(p).resolve() for p in sys.argv[1:]))
