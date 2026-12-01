"""Independent native authorization, source-observation and revision interleavings for U05/U09."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests/ui")]
from review_ops_fixture import register_review,register_ops,TENANT


def run(key,inputs,pg,querypython,dbt,python,packages,schemas,out):
    out.mkdir(parents=True,exist_ok=False)
    checks=[]
    def check(name,a,b):
        checks.append(dict(case=name,observed=a,expected=b,passed=a==b))
    def blocked(f):
        try:f()
        except (ValueError,PermissionError):return True
        return False
    with ExitStack() as stack:
        if key=="U05":
            view,ids,resources=register_review(stack,inputs,pg,out/"native",query_python=querypython,dbt_python=dbt,validator_python=python,packages=packages,schemas=schemas)
            princ=lambda actor:dict(tenant=TENANT,actor=actor,role=ids[actor])
            a=princ("plan-analyst");rev=lambda:next(r["revision"] for r in view.list(a) if r["id"]=="action")
            initial=rev()
            def propose(n):
                try:return view.execute(a,"propose_action","action",initial,{"quantity":n})["summary"]["decision"]["parameters"]["quantity"]
                except (ValueError,PermissionError):return 0
            with ThreadPoolExecutor(2) as pool:values=list(pool.map(propose,(3,7)))
            check("concurrent real plan source has one accepted version",sorted(v!=0 for v in values),[False,True])
            check("one committed revision",rev(),initial+1)
            grant=view.resolve(a);head=view._head(grant,"action",TENANT)
            check("independent planner source matches winning request",head["plan"]["parameters"]["quantity"],sum(values))
            check("stored plan is bound to current digest",head["digest"]==view.execute(a,"impact","action",rev(),{})["summary"]["plan_sha256"],True)
            check("strict type under numeric field",blocked(lambda:view.execute(a,"propose_action","action",rev(),{"quantity":True})),True)
            check("different role cannot validate",blocked(lambda:view.execute(a,"validate","query",1,{})),True)
            check("foreign principal cannot obtain previews",blocked(lambda:view.list(dict(a,tenant="site_west"))),True)
            check("proposal did not change during rejected input",rev(),initial+1)
        else:
            view,ids,resources=register_ops(inputs,out/"native")
            princ=lambda actor:dict(tenant=TENANT,actor=actor,role=ids[actor])
            a=princ("ops-auditor");rows=view.list(a)
            k=rows[0]["id"];n=rows[0]["revision"]
            index=json.loads((out/"native/index.json").read_bytes())
            check("only source-qualified run records",sorted(r["id"] for r in rows if r["id"].startswith("run/")),
                  sorted("run/"+k for k in index["runs"]))
            check("auditor can also read profile health",[r["id"] for r in rows if r["id"].startswith("profile/")],["profile/local"])
            check("auditor privileged replay denied",blocked(lambda:view.execute(a,"run_tests",k,n,{})),True)
            check("auditor can obtain native source-bound manifest",view.execute(a,"manifest",k,n,{})["summary"]["index_sha256"],resources["index"])
            check("foreign tenant cannot enumerate histories",blocked(lambda:view.list(dict(a,tenant="site_west"))),True)
            with closing(sqlite3.connect(resources["policy"])) as db,db:
                db.execute("UPDATE grants SET enabled=0 WHERE operation='report'")
            check("post-load authority revocation stops prior correct handle",blocked(lambda:view.execute(a,"manifest",k,n,{})),True)
            ops=princ("ops-admin") if "ops-admin" in ids else princ(next(k for k in ids if k.startswith("ops-") and any(r["id"].startswith("profile/") for r in view.list(princ(k))) ))
            row=next(r for r in view.list(ops) if r["id"].startswith("profile/"))
            check("same native version rejects boolean",blocked(lambda:view.execute(ops,"config_propose",row["id"],True,{"application_version":"2.0"})),True)
            check("unregistered received configuration operation",blocked(lambda:view.execute(ops,"config_propose",row["id"],row["revision"],{"application_version":"2.0","trusted":True})),True)
            with closing(sqlite3.connect(resources["deploy_db"].resolve().as_uri()+"?mode=ro",uri=True)) as db:
                check("no site action taken by denied proposal",db.execute("SELECT count(*) FROM live WHERE body IS NOT NULL").fetchone()[0],0)
    (out/"checks.json").write_text(json.dumps(checks,indent=2)+"\n")
    if not all(x["passed"] for x in checks):raise AssertionError([x for x in checks if not x["passed"]])
    print(len(checks))


if __name__=="__main__":run(sys.argv[1],*(Path(v).resolve() for v in sys.argv[2:]))
