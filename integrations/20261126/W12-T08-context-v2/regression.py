"""Run development regression through the versioned workspace, CLI and a real browser on a private instance."""
from argparse import Namespace
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import gettempdir,TemporaryDirectory

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import launch
from observations import verify_chain
ROOT=launch.ROOT


def run(system_python,out):
    out.mkdir(parents=True,exist_ok=False)
    lock=launch.verify()
    from adapters.agent.reference.session_store import decode
    from eaief.ui.__main__ import http
    from overlay import ACTOR,TENANT,provisions
    temp=Path(gettempdir())
    checks=[]
    def check(label,got,want):
        row=dict(test=label,actual=got,expected=want)
        checks.append(row)
        (out/"checks.json").write_text(json.dumps(checks,ensure_ascii=False,indent=2)+"\n","utf8")
        if got!=want:
            (out/"failed.json").write_text(json.dumps(row,ensure_ascii=False,indent=2),"utf8")
            raise AssertionError(row)
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        work=Path(folder)
        source=work/"sources.sqlite"
        raw=(HERE/"sample.json").read_bytes()
        provisions(source,raw)
        args=Namespace(inputs=ROOT/".runtime/verified",pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
            query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",validator_python=system_python,
            packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125",
            session_file=work/"session",source_db=source,port=0)
        with launch.workspace(args) as mounted:
            binding=decode(args.session_file.read_bytes())
            port,tokens=binding["port"],binding["actors"]
            def get(actor,view):
                code,body,_=http(port,tokens[actor],"/api/views/"+view)
                return code,json.loads(body)
            def post(actor,view,key,rev,op,params=None,cli=False):
                body=dict(record_id=key,revision=rev,operation=op,parameters=params or {})
                if cli:
                    path=work/"command.json"
                    path.write_text(json.dumps(body,ensure_ascii=False),"utf8")
                    reply=json.loads(subprocess.check_output([sys.executable,"-I","-B","-X","utf8",HERE/"launch.py","action",
                        "--session-file",args.session_file,"--actor",actor,"--view",view,"--request",path]))
                    return reply["status"],reply["body"]
                code,data,_=http(port,tokens[actor],"/api/views/"+view,body)
                return code,json.loads(data)
            def command(actor,key,op,params=None,cli=False):
                rev=next(d["revision"] for d in get(actor,"U05")[1]["items"] if d["id"]==key)
                code,reply=post(actor,"U05",key,rev,op,params,cli)
                check(actor+"/"+op,code,200)
                return reply["result"]["summary"]
            check("all registered view IDs",sorted(mounted),["U01","U02","U03","U05","U06","U07","U08","U09"])
            key="capacity-morning"
            u01=get(ACTOR,"U01")[1]["items"]
            check("real U01 intake binds original source bytes",u01[0]["scope"],"CAP-04/sha256:"+sha256(raw).hexdigest())
            listed=json.loads(subprocess.check_output([sys.executable,"-I","-B","-X","utf8",HERE/"launch.py","query",
                "--session-file",args.session_file,"--actor",ACTOR,"--view","U05"]))
            check("CLI / HTTP same native resource row",listed["body"]["items"],get(ACTOR,"U05")[1]["items"])
            result=command(ACTOR,key,"impact",cli=True)
            (out/"positive.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n","utf8")
            verify_chain("normal",result,check)
            check("sample options by key",result["options"],{"Cross-training":{"cost":12,"extra_capacity":15,"remaining_unmet":4,"feasible":True},
                "Additional shifts":{"cost":18,"extra_capacity":20,"remaining_unmet":0,"feasible":False}})
            check("resource read traces current source",[result["initial_unmet"],result["counterevidence_unmet"],result["state"],
                result["source_sha256"]],[19,0,"pending_human_decision",sha256(raw).hexdigest()])
            check("resource identity cannot use old plan commands",post(ACTOR,"U05",key,1,"propose_action",{"quantity":4})[0],403)
            check("plan principal cannot address another person's resource task",post("plan-analyst","U05",key,0,"impact")[0],403)
            check("unassigned identity cannot open U05",get("task-requester","U05")[0],403)
            principal="plan-analyst"
            check("old query/action records",sorted(r["id"] for r in get(principal,"U05")[1]["items"]),["action","query"])
            q=command(principal,"query","propose_query")
            check("actual existing source query",command(principal,"query","preview_sql")["observed"]["status"],"ok")
            a=command(principal,"action","propose_action",{"quantity":3},True)
            check("existing action remains a draft",[a["decision"]["parameters"],a["approval"]],[{"quantity":3},"required"])
            eng=command("plan-engineer","engineering","propose_engineering",cli=True)
            ci=command("plan-engineer","engineering","ci_report")
            check("real engineering CI uses same plan and four reports",[ci["plan_sha256"],ci["outputs"]],[eng["plan_sha256"],["v1/A","v1/B","v2/A","v2/B"]])
            check("old plan-reviewer impact",command("plan-reviewer","engineering","impact")["affected"][0]["id"],"work_fact")
            check("old independent validation",command("plan-reviewer","query","validate")["status"],"pass")
            code,data,_=http(port,tokens[ACTOR],"/api/workspace-ticket",{})
            check("resource browser ticket",code,200)
            browser=subprocess.check_output([system_python,"-I","-B","-X","utf8",HERE/"ui_check.py",str(port)],
                input=json.dumps(dict(ticket=json.loads(data)["ticket"],key=key)).encode())
            check("browser readback matches exact CLI result",json.loads(browser),result)
            variant_observations={}
            for suffix in ("missing-budget","absent-gold","incorrect-gold"):
                k=key+"-"+suffix
                doc=dict(json.loads(raw),scenario=k)
                if suffix=="missing-budget":del doc["budget"]
                blob=json.dumps(doc,ensure_ascii=False,sort_keys=True).encode()
                sp=sha256(blob).hexdigest()
                g=json.loads((HERE/"sample-gold.json").read_bytes())
                if suffix=="incorrect-gold":next(iter(g["options"].values()))["cost"]+=1
                with closing(sqlite3.connect(source)) as db,db:
                    db.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",(TENANT,ACTOR,k,blob))
                    if suffix!="absent-gold":
                        db.execute("INSERT INTO resource_oracles VALUES(?,?,?,?,?)",(TENANT,ACTOR,k,sp,json.dumps(g).encode()))
                check(suffix+" U01 task intake",post(ACTOR,"U01",k,0,"create_task",
                      dict(prompt="Review registered composite budget and retain human decision.",scope="CAP-04/sha256:"+sp))[0],200)
                full=command(ACTOR,k,"impact")
                c=full["context_chain"]
                check(suffix+" descriptive projection withheld",[c["status"],c["receipts"],"v1" in c],["missing_evidence",[],False])
                if suffix=="incorrect-gold":
                    check(suffix+" native numeric qualification withheld",c["numeric_validation"]["validation"]["validation"]["status"],"fail")
                else:
                    check(suffix+" exact reason",c["gaps"],["budget" if suffix=="missing-budget" else "registered_numeric_oracle"])
                variant_observations[k]=full
            (out/"negative.json").write_text(json.dumps(variant_observations,ensure_ascii=False,indent=2)+"\n","utf8")
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE current_sources SET enabled=0 WHERE task=?",(key,))
            check("real source withdrawal",post(ACTOR,"U05",key,1,"impact")[0],403)
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE current_sources SET enabled=1,body=? WHERE task=?",(raw+b" ",key))
            check("revised source requires fresh U01 pin",post(ACTOR,"U05",key,1,"impact")[0],409)
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE current_sources SET body=? WHERE task=?",(raw,key))
                db.execute("UPDATE resource_context_policy SET enabled=0 WHERE actor=?",(ACTOR,))
            check("current business policy withdrawal denies old projection",post(ACTOR,"U05",key,1,"impact")[0],403)
            with closing(sqlite3.connect(source)) as db,db:
                db.execute("UPDATE resource_context_policy SET enabled=1,acl_epoch=acl_epoch+1 WHERE actor=?",(ACTOR,))
            check("a new ACL generation cannot silently reuse the old context",post(ACTOR,"U05",key,1,"impact")[0],403)
            check("read-only comparison preserved U01 revision",next(i["revision"] for i in get(ACTOR,"U01")[1]["items"] if i["id"]==key),1)
    report=dict(subject_path=(HERE/"build.json").relative_to(ROOT).as_posix(),subject_sha256=sha256((HERE/"build.json").read_bytes()).hexdigest(),
        producer_id="Codex /root/platform",measured_at=datetime.now(timezone.utc).isoformat(),archive=lock["archive_sha256"],
        class_of_work="internal isolated development integration regression",formal_retest=None,checks=checks,
        readbacks=dict(resource=result,legacy_query=q,legacy_action=a,legacy_ci=ci))
    (out/"measurements.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n","utf8")
    print(report["subject_sha256"],len(checks))


if __name__=="__main__":run(*(Path(a).resolve() for a in sys.argv[1:]))
