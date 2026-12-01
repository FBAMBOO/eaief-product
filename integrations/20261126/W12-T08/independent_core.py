"""Independent native observations for the versioned CAP-04 workspace, including two unpublished fixtures."""
from argparse import Namespace
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import gettempdir,TemporaryDirectory
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import launch


def run(validator,replay,out):
    observed=[]
    def chk(name,got,want):
        observed.append(dict(test=name,actual=got,expected=want,passed=got==want))
        if want!=got:raise AssertionError(observed[-1])
    expected="beac99c332e63b35041a314a6bb22fec3a60ba1e6ec0d87d85e0c00c48423b29"
    manifest=HERE/"build.json"
    chk("precise submitted subject",sha256(manifest.read_bytes()).hexdigest(),expected)
    lock=launch.verify()
    with ZipFile(HERE/"overlay.zip") as z:
        for name,sha in lock["archive_members"].items():
            chk("member "+name,sha256(z.read(name)).hexdigest(),sha)
    from adapters.agent.reference.session_store import decode
    from eaief.ui.__main__ import http
    from overlay import provisions
    rawcheck=json.loads((replay/"measurements.json").read_bytes())
    producer_rows=rawcheck["checks"]
    for row in producer_rows:chk("separate full replay "+row["test"],row["actual"],row["expected"])
    sample=json.loads((HERE/"sample.json").read_bytes())
    new=sample|dict(baseline={"demand":49,"capacity":34},budget=9,counterevidence={"demand":60,"capacity":51},
        options=[{"id":"rotate","units":3,"unit_cost":3,"unit_capacity":5},{"id":"extend","units":1,"unit_cost":10,"unit_capacity":16}])
    incomplete=new|dict(budget=None,counterevidence=None)
    packed=lambda x:json.dumps(x,sort_keys=True,ensure_ascii=False).encode("utf8")
    temp=Path(gettempdir())
    with TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp=Path(td);db=tmp/"source.sqlite"
        with closing(sqlite3.connect(db)) as cx,cx:
            provisions(db,packed(sample))
            for key,data in (("signed-rotation",new),("budget-unresolved",incomplete)):
                cx.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",("site_east","resource-requester",key,packed(data)))
        args=Namespace(inputs=launch.ROOT/".runtime/verified",pg_bin=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
            query_python=temp/"e3q11a/dbt/python.exe",dbt_python=temp/"e3q11c/dbt/python.exe",validator_python=validator,
            packages=temp/"eaief_e2_reportviewer_packages",schemas=temp/"eaief-e3-rdl-schema-1125",session_file=tmp/"session",source_db=db,port=0)
        with launch.workspace(args):
            session=decode(args.session_file.read_bytes());actor=session["actors"]["resource-requester"]
            def get(view):
                code,raw,_=http(session["port"],actor,"/api/views/"+view)
                chk(view+" status",code,200)
                return {r["id"]:r for r in json.loads(raw)["items"]}
            def post(key,rev):
                code,raw,_=http(session["port"],actor,"/api/views/U05",dict(operation="impact",record_id=key,revision=rev,parameters={}))
                return code,json.loads(raw)
            first=get("U01");second=get("U05")
            effects={}
            for key,data in (("signed-rotation",new),("budget-unresolved",incomplete)):
                chk(key+" matching scope",first[key]["scope"],"CAP-04/sha256:"+sha256(packed(data)).hexdigest())
                chk(key+" same declared revision",first[key]["revision"],second[key]["revision"])
                code,body=post(key,first[key]["revision"])
                chk(key+" successful read",code,200)
                result=body["result"]["summary"];effects[key]=result
                chk(key+" original refs",result["source_sha256"],sha256(packed(data)).hexdigest())
                chk(key+" demand minus capacity",result["initial_unmet"],15)
                for choice,cost,capacity,affordable in (("rotate",9,15,True),("extend",10,16,False)):
                    chk(key+" "+choice,result["options"][choice],dict(cost=cost,extra_capacity=capacity,remaining_unmet=0,feasible=affordable if data["budget"] is not None else None))
                chk(key+" counterevidence",result["counterevidence_unmet"],9 if data["budget"] is not None else None)
                chk(key+" decision holder",result["state"],"pending_human_decision")
                chk(key+" causal status",result["causal_claim"],"unsupported")
            with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as native:
                rows=native.execute("SELECT task,body FROM current_sources ORDER BY task").fetchall()
                chk("no native source mutation",[(k,sha256(v).hexdigest()) for k,v in rows],[(k,sha256(packed(v)).hexdigest()) for k,v in sorted({"capacity-morning":sample,"signed-rotation":new,"budget-unresolved":incomplete}.items())])
            with closing(sqlite3.connect(db)) as changed,changed:
                changed.execute("UPDATE current_sources SET enabled=0 WHERE task='signed-rotation'")
            code,_=post("signed-rotation",first["signed-rotation"]["revision"])
            chk("source revocation at next call",code,403)
            chk("unrelated task remains readable",post("budget-unresolved",first["budget-unresolved"]["revision"])[0],200)
    out.mkdir(parents=True,exist_ok=True)
    (out/"holdout.json").write_text(json.dumps(dict(results=effects,checks=observed),ensure_ascii=False,indent=2)+"\n","utf8")
    receipt=dict(node_id="W12-T08",producer_id="Codex /root/platform",reviewer_id="Codex /root/core",reviewed_at=datetime.now(timezone.utc).isoformat(),
        subject_sha256=expected,subject_path=manifest.relative_to(launch.ROOT).as_posix(),status="BOUNDED_TECHNICAL_ACCEPT",checks=len(observed),
        readback_sha256=sha256((out/"holdout.json").read_bytes()).hexdigest(),replay_sha256=sha256((replay/"measurements.json").read_bytes()).hexdigest(),
        scope="Internal versioned U01/U05 workspace only. Fresh client/browser and existing plan regression plus new source-bound options, budget uncertainty and source withdrawal. Separate CASE-04 permit pending.")
    (out/"review.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+"\n","utf8")
    print(len(observed),sha256((out/"review.json").read_bytes()).hexdigest())


if __name__=="__main__":run(*(Path(v).resolve() for v in sys.argv[1:]))
