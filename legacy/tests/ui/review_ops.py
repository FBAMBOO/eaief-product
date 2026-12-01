"""Exercise the released workspace, CLI and independent durable state for plan review and operations."""
from contextlib import closing,ExitStack
from hashlib import sha256
from http.client import HTTPConnection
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
from urllib.parse import urlencode

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from adapters.agent.reference import ReferenceHost,credential_hash
from adapters.agent.reference.http import serve
from eaief.ui import Workspace
from review_ops_fixture import register_review,register_ops,TENANT


def run(view,inputs,pg,qpy,dbt,interpreter,packages,schemas,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,actual,expected):
        checks.append(dict(case=name,actual=actual,expected=expected,passed=actual==expected))
        if actual!=expected:
            (out/"failure.json").write_text(json.dumps(checks[-1],ensure_ascii=False,indent=2),"utf8")
            raise AssertionError(checks[-1])
    with TemporaryDirectory(prefix="eaief-view-",ignore_cleanup_errors=True) as t, ExitStack() as stack:
        scratch=Path(t)
        if view=="U05":
            unit,ids,observer=register_review(stack,inputs,pg,scratch/"plan",query_python=qpy,dbt_python=dbt,
                validator_python=interpreter,packages=packages,schemas=schemas)
            start="plan-analyst"
        else:unit,ids,observer=register_ops(inputs,scratch/"ops");start="ops-auditor"
        origin=scratch/"host.sqlite"
        ids=dict(ids,outsider="visitor",**{"foreign-tenant":ids[start]})
        tokens={actor:secrets.token_urlsafe(32) for actor in ids}
        with closing(sqlite3.connect(origin)) as db,db:
            db.executescript((ROOT/"adapters/agent/reference/authority.sql").read_text("utf8"))
            for actor,role in ids.items():
                tenant="site_west" if actor=="foreign-tenant" else TENANT
                profile=json.dumps({"views":[] if actor=="outsider" else [view]}).encode()
                db.execute("INSERT INTO host_sessions VALUES(?,?,?,?,1,?,1,?)",(credential_hash(tokens[actor]),tenant,actor,role,int(time())+3600,profile))
        host=ReferenceHost(origin,None,None,None,None,None,None)
        w=Workspace({view:unit})
        server=stack.enter_context(serve(host,workspace=w))
        port=server["port"]
        def api(actor,args=None,query=None):
            path="/api/views/"+view+("?"+urlencode(query) if query else "")
            with closing(HTTPConnection("127.0.0.1",port,timeout=160)) as c:
                c.request("POST" if args else "GET",path,json.dumps(args).encode() if args else None,
                          headers={"Authorization":"Bearer "+tokens[actor],"Content-Type":"application/json"})
                reply=c.getresponse()
                raw=reply.read()
                return reply.status,json.loads(raw) if "application/json" in reply.getheader("Content-Type") else raw.decode("utf-8-sig")
        def cli(actor,args=None):
            mode="action" if args else "query"
            cmd=[sys.executable,"-I","-B","-X","utf8",ROOT/"src/eaief/ui/__main__.py",mode,"--port",str(port),"--view",view]
            if args:
                f=scratch/"request.json"
                f.write_text(json.dumps(args),"utf8")
                cmd+=["--request",f]
            return json.loads(subprocess.check_output(cmd,env=os.environ|{"EAIEF_WORKSPACE_SESSION":tokens[actor]}))
        def command(actor,record,op,parameters=None,revision=None,cli_mode=False):
            if revision is None:revision=next(r["revision"] for r in api(actor)[1]["items"] if r["id"]==record)
            args=dict(operation=op,record_id=record,revision=revision,parameters=parameters or {})
            if cli_mode:
                response=cli(actor,args)
                return response["status"],response["body"]
            return api(actor,args)
        def result(*args,**kw):
            code,body=command(*args,**kw)
            if code!=200:raise AssertionError((args,code,body))
            return body["result"]["summary"]
        env=dict(ticket=w.ticket(tokens[start]),denied_ticket=w.ticket(tokens["outsider"]),other_token=tokens[start])
        if view=="U09":
            env.update(other_ticket=w.ticket(tokens["ops-admin"]),transition=[[tokens[a],v] for a,v in
                (("ops-admin","config_propose"),("ops-check","config_validate"),("ops-release","config_activate"))])
        subprocess.run([interpreter,"-I","-B","-X","utf8",ROOT/"tests/ui/review_ops_browser.py",str(port),view,out],
            check=True,env=os.environ|{"EAIEF_UI_REVIEW_VISIT":json.dumps(env)})
        checks.extend(json.loads((out/"browser.json").read_bytes()))
        check("equivalent CLI and API visible records",cli(start)["body"]["items"],api(start)[1]["items"])
        check("foreign tenant export refused",api("foreign-tenant",query={"format":"csv"})[0],403)
        check("unassigned caller refused",api("outsider")[0],403)
        first=api(start,query={"limit":1})[1]
        second=api(start,query={"limit":1,"cursor":first["next_cursor"]})[1]
        check("bounded distinct pages",first["items"][0]["id"]!=second["items"][0]["id"],True)
        check("exact label search and export",api(start,query={"q":"absent","format":"csv"})[1].count("\n"),1)
        if view=="U05":
            analyst,engineer,reviewer="plan-analyst","plan-engineer","plan-reviewer"
            current=result(analyst,"action","propose_action",{"quantity":4},cli_mode=True)
            check("UI and CLI business decision equivalence",current["decision"]["parameters"],{"quantity":4})
            check("new contents still require approval",current["approval"],"required")
            query=result(analyst,"query","propose_query")
            report=result(analyst,"query","preview_sql")
            check("live bound source observed",report["observed"]["status"],"ok")
            check("same query keys as SQL parameters",report["observed"]["parameters"]["cutoff"],20)
            validation=result(reviewer,"query","validate",cli_mode=True)
            check("independent validator reopened",observer["validator"]["validator"].reopen(validation["reference"])["validation"]["status"],"pass")
            proposal=result(engineer,"engineering","propose_engineering",cli_mode=True)
            impact=result(reviewer,"engineering","impact")
            check("registered impact",impact["affected"][0]["id"],"work_fact")
            build=result(engineer,"engineering","ci_report")
            check("four compiled report outputs",build["outputs"],["v1/A","v1/B","v2/A","v2/B"])
            with closing(sqlite3.connect(observer["port"].ledger)) as db:
                native=json.loads(db.execute("SELECT manifest FROM build WHERE id=?",(build["build"],)).fetchone()[0])
            check("physical CI matches UI",native["verified_sha256"],build["ci_sha256"])
            check("CI plan binding",build["plan_sha256"],proposal["plan_sha256"])
            check("arbitrary query refused",command(analyst,"query","preview_sql",{"sql":"SELECT 1"})[0],400)
            check("self validation denied",command(analyst,"query","validate")[0],403)
            check("stale revision denied",command(analyst,"action","propose_action",{"quantity":3},revision=1)[0],409)
            with closing(sqlite3.connect(observer["env"]["planner"].ledger)) as db:
                latest=db.execute("SELECT revision,record FROM proposals WHERE id LIKE '%/action' ORDER BY revision DESC LIMIT 1").fetchone()
            check("direct planner state matches current decision",json.loads(latest[1])["parameters"]["quantity"],4)
            check("fresh original digest on repeated input after supersession",latest[0],current["reference"]["revision"])
            proof=dict(query=report["observed"],validation=validation,ci=build,action=current,impact=impact)
        else:
            auditor,evaluator,admin,checker,releaser,backup,restore="ops-auditor","ops-evaluator","ops-admin","ops-check","ops-release","ops-backup","ops-restore"
            manifest=result(auditor,"run/complete","manifest",cli_mode=True)
            check("CLI and browser run agree",manifest["population"],16)
            check("independent expected index",manifest["index_sha256"],observer["index"])
            check("cost unknown surfaced",result(auditor,"run/complete","cost")["cost"]["unknown"],16)
            check("different downstream states",sorted(result(evaluator,"run/different_status","tests")["states"]),["blocked","completed","failed","not_run","timeout"])
            check("unmeasured safety surfaced",len(result(evaluator,"run/unknown_safety","differences")["security_unknown"]),4)
            check("trace links original observations",len(result(auditor,"run/complete","trace")["cell_receipts"]),16)
            check("runnable local evaluator",result(evaluator,"run/complete","run_tests",cli_mode=True)["score"],1.0)
            check("read-only evaluator role denied replay",command(auditor,"run/complete","run_tests")[0],403)
            key="profile/local"
            check("release action requires separate roles",command(admin,key,"config_activate",{"application_version":"2.0"})[0],403)
            proposed={"application_version":"2.0"}
            check("unreviewed version held",command(releaser,key,"config_activate",proposed)[0],403)
            for actor,op in [(admin,"config_propose"),(checker,"config_validate"),(releaser,"config_activate")]: result(actor,key,op,proposed)
            recovery=result(backup,key,"backup")["encrypted_snapshot_ref"]
            isolated=result(restore,key,"restore_isolated",{"ref":recovery})["isolation_ref"]
            check("recovery before independent verification withheld",command(releaser,key,"restore_enable_traffic",{"ref":isolated})[0],403)
            result(checker,key,"verify_restore",{"ref":isolated})
            result(releaser,key,"restore_enable_traffic",{"ref":isolated},cli_mode=True)
            rollback={"application_version":"1.0","rolls_back_revision":1}
            for actor,op in [(admin,"config_propose"),(checker,"config_validate"),(releaser,"config_activate")]:result(actor,key,op,rollback)
            with closing(sqlite3.connect(observer["deploy_db"])) as db:
                rev,body,serving=db.execute("SELECT revision,body,serving_ref FROM live WHERE tenant=?",(TENANT,)).fetchone()
                audit=db.execute("SELECT actor,verb,revision,outcome FROM audit WHERE verb!='health' ORDER BY id").fetchall()
                blob=db.execute("SELECT blob FROM backups WHERE pin=?",(recovery,)).fetchone()[0]
            check("independent config rollback",[rev,json.loads(body)["application_version"]],[3,"1.0"])
            check("independently read encrypted backup",sha256(blob).hexdigest(),recovery)
            check("native recovery activation",serving,isolated)
            proof=dict(rollback_revision=rev,snapshot=recovery,recovery=isolated,run=manifest,native_audit=audit)
        (out/"backend.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2),"utf8")
        with closing(sqlite3.connect(origin)) as db,db:db.execute("UPDATE host_sessions SET generation=generation+1,enabled=0 WHERE actor=?",(start,))
        check("withdrawn principal denied in CLI",cli(start)["status"],403)
        check("withdrawn principal denied CSV",api(start,query={"format":"csv"})[0],403)
    seal=run_path(str(ROOT/"tests/analytics/product.py"))["seal"]
    components=["src/eaief/ui/view_"+view[-1]+"/__init__.py","tests/ui/review_ops_fixture.py","tests/ui/review_ops_browser.py","tests/ui/review_ops.py"]
    seal("W11-"+view,out,inputs,components,checks,"Native backend, reference host, Chromium keyboard path, authorized JSON/CSV and same CLI; isolated provisioned identities.",
         "service/python tests/ui/review_ops.py "+view+" <verified> <pg> <query-python> <dbt-python> <system-python> <packages> <schemas> <new-evidence>")

if __name__=="__main__":run(sys.argv[1],*(Path(p).resolve() for p in sys.argv[2:]))
