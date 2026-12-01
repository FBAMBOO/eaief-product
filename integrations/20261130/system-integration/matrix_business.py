"""Observe authorized U05 comparisons and M13 candidate-only feedback per matrix cell."""
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
import json
import runpy
import sqlite3
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from matrix_cells import ROOT,INPUT,inventory,pin,reader
sys.path[:0]=[str(ROOT),str(ROOT/"src")]


def decisions(cells,tmp):
    launcher=runpy.run_path(str(ROOT/"integrations/20261130/context-inspector/workspace.py"))
    from eaief.ui.__main__ import http
    goldfile=ROOT/"evidence/W12-T08/formal-context-v2-001/observations.json"
    archived=json.loads(goldfile.read_bytes())["normal"]
    selected=("initial_unmet","options","budget","counterevidence_unmet","causal_claim","state")
    base={k:archived["comparison"][k] for k in selected}
    result=[]
    with launcher["running"](tmp,launcher["defaults"]()) as (session,source,_,_):
        port=session["port"];token=session["actors"]["resource-requester"]
        oracle=ROOT/"tests/system/cases/CASE-04/oracle"
        pins=json.loads((oracle/"preregistration.json").read_bytes())["pins"]
        raw_source=(oracle/"source.json").read_bytes();raw_gold=(oracle/"expected.json").read_bytes()
        assert pin(raw_source)==pins["source.json"] and pin(raw_gold)==pins["expected.json"]
        with closing(sqlite3.connect(source)) as native,native:
            native.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",("site_east","resource-requester","CASE-04",raw_source))
            native.execute("INSERT INTO resource_oracles VALUES(?,?,?,?,?)",("site_east","resource-requester","CASE-04",pin(raw_source),raw_gold))
        task=next(t for t in json.loads((INPUT/"F11/input_v1/benchmark/dataset.json").read_bytes())["tasks"] if t["id"]=="T04")
        code,_,_=http(port,token,"/api/views/U01",dict(operation="create_task",record_id="CASE-04",revision=0,
                      parameters=dict(prompt=task["prompt"],scope="CAP-04/sha256:"+pin(raw_source))))
        assert code==200
        def call(payload=None):
            status,raw,_=http(port,token,"/api/views/U05",payload)
            assert status==200
            return json.loads(raw)
        def snapshot():
            with reader(source) as db:
                raw,=db.execute("SELECT body FROM current_sources WHERE actor=? AND task='CASE-04' AND enabled=1",("resource-requester",)).fetchone()
                return pin(raw),json.loads(raw)
        previous=None
        for cell in cells:
            before,inputs=snapshot()
            assert inputs==archived["source"] and before==archived["source_sha256"]
            row,=[r for r in call()["items"] if r["id"]=="CASE-04"]
            summary=call(dict(operation="impact",revision=row["revision"],record_id=row["id"],parameters={}))["result"]["summary"]
            chain=summary["context_chain"]
            metric=chain["numeric_validation"]["validation"]["validation"]
            current={k:summary[k] for k in selected}
            assert current==base and snapshot()[0]==before and metric["status"]=="pass" and metric["actual"]["differences"]==0
            assert not chain["staffing_authorized"] and chain["staffing_gate"]["decision"]=="Blocked" and chain["status"]=="pending_human_decision"
            assert sum(x["cost"]<=summary["budget"] for x in summary["options"].values())==2
            if previous is not None:assert previous==chain["receipts"]
            previous=chain["receipts"]
            result.append(cell|dict(authority_source=before,comparison=current,gate=chain["staffing_gate"]["decision"],
                                    staffing_authorized=chain["staffing_authorized"],validation=metric["actual"],
                                    receipt_ids=chain["receipts"],current_revision=row["revision"],resource_sha256_after=snapshot()[0]))
    return result


def knowledge(cells,tmp):
    import rfc8785
    sys.path.insert(0,str(ROOT/"tests/knowledge"))
    from authority_fixture import NativeKnowledge,SCOPE
    original=runpy.run_path(str(INPUT/"F11/input_v1/pilot/fixture.py"))
    with closing(original["make_db"]()) as db:
        before=db.execute("SELECT sum(units) FROM work_fact WHERE work_mode='production'").fetchone()[0]
        joined=db.execute("""SELECT sum(w.units) FROM work_fact w JOIN time_fact t USING(employee_id,work_date)
            WHERE w.work_mode='production' AND t.work_mode='production'""").fetchone()[0]
    assert joined>before
    tenant="site_east"
    src=NativeKnowledge(tmp,tenants=[tenant])
    author=src.service(INPUT,"author",tenant);r=src.service(INPUT,"reader",tenant)
    records=[]
    for cell in cells:
        key="join-grain-"+cell["cell"]
        refs={role:[tenant,kind,key+"/"+role,1] for role,kind in (("claim","information"),("original","evidence"))}
        desc="Summarize the workload and hours by employee and by date, then press the key and independently verify the sum before and after the aggregation."
        fact=dict(task="T06",scope="SIM production facts",lesson=desc,original_units=before,raw_join_units=joined,
                  source=pin((INPUT/"F11/input_v1/pilot/fixture.py").read_bytes()),drafts={k:v["response"] for k,v in cell["drafts"].items()})
        raw=rfc8785.dumps(fact)
        ev=rfc8785.dumps(dict(scope=SCOPE,source_fixture=fact["source"],claim=pin(raw),original_units=before,raw_join_units=joined))
        meta=dict(tenant=tenant,knowledge_id=key,content_revision=1,claim_ref=refs["claim"],content_digest="sha256:"+pin(raw),
                  scope=list(SCOPE),evidence_refs=[refs["original"]],effective_from=1,effective_until=26,policy_epoch=1)
        with closing(sqlite3.connect(src.auth)) as db,db:
            for role,blob in (("claim",raw),("original",ev)):
                db.execute("INSERT INTO source_objects VALUES(?,?,?,?,?,?,?,1)",(*refs[role],rfc8785.dumps(SCOPE),pin(blob),blob))
        assert author.feedback(meta,raw)==2
        with reader(src.state) as db:
            body,=db.execute("SELECT body FROM documents WHERE tenant=? AND knowledge_id=? AND revision=1",(tenant,key)).fetchone()
            history=db.execute("SELECT state_revision,state FROM history WHERE tenant=? AND knowledge_id=? AND revision=1 ORDER BY state_revision",(tenant,key)).fetchall()
        assert history==[(1,"raw"),(2,"candidate")] and body==raw
        try:r.read(key,1,SCOPE)
        except PermissionError:operational_access="inactive"
        else:raise AssertionError("Candidate entered operational use")
        records.append(cell|dict(knowledge_id=key,original_units=before,raw_join_units=joined,lesson=desc,source_fixture=fact["source"],
                                 claim=pin(body),independent_evidence=pin(ev),source_history=history,operational_read=operational_access))
    with reader(src.auth) as db:assert db.execute("SELECT count(*) FROM attestations").fetchone()[0]==0
    return records


if __name__=="__main__":
    task=sys.argv[1];out=Path(sys.argv[2]);out.mkdir(exist_ok=False,parents=True)
    cells=inventory(task)
    with TemporaryDirectory(prefix="eaief-matrix-business-",ignore_cleanup_errors=True) as tmp:
        results={"T04":decisions,"T06":knowledge}[task](cells,Path(tmp))
    doc=dict(task=task,environment="LOCAL_SIM",time_utc=datetime.now(timezone.utc).isoformat(),cell_count=len(results),rows=results,
             reuse={"T04":"Same registered fixture and prepared context; each cell reopens its source, operates authenticated U05 impact and reads M09 and source after.",
                    "T06":"One synthetic native authority. Each cell submits a distinct claim and rereads its stored original, history and scope."}[task],
             attribution="Two drafts bound per cell; deterministic business operations use the signed task input and a separate local authority.",
             code=pin(Path(__file__).read_bytes()),formal_acceptance=None)
    (out/"manifest.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2),"utf8")
    print(task,len(results),flush=True)
