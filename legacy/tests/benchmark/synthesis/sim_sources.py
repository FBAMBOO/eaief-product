"""Read only synthetic source fields. Gold, assertions and expected answers never enter the corpus."""
from contextlib import closing
from pathlib import Path
from hashlib import sha256
import json
import runpy
import sqlite3

ROOT=Path(__file__).resolve().parents[3]
VERIFIED=ROOT/".runtime/verified"

def digest(blob):
    return sha256(blob).hexdigest()

def raw(path):
    return json.loads((ROOT/path).read_bytes())

def build(db):
    groups=[]
    def add(case,kind,name,data,path):
        blob=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        ref=digest((ROOT/path).read_bytes())
        groups.append((case,kind,name,blob,ref,"SIM","analyst",1))
    pilot=VERIFIED/"F11/input_v1/pilot"
    fixture=pilot/"fixture.py"
    with closing(runpy.run_path(str(fixture))["make_db"]()) as source:
        data=[list(r) for r in source.execute((pilot/"query_sqlite.sql").read_text("utf8"),dict(m1="2026-10",m2="2026-11",cutoff=20))]
        add("CASE-01","data","monthly",data,pilot/"query_sqlite.sql")
        add("CASE-02","data","time modes",[list(r) for r in source.execute("SELECT work_mode, COUNT(*), SUM(hours) FROM time_fact GROUP BY work_mode")],fixture)
    add("CASE-01","definition","matched periods",dict(cutoff_day=20,measure="production units / production hours",key="employee/day before team aggregation"),pilot/"query_sqlite.sql")
    add("CASE-02","definition","current rule",dict(numerator_mode="production",denominator_mode="production",known_source="local matched-period SQL"),pilot/"query_sqlite.sql")
    f="evidence/W12-T07/attempt-003/deliverable/observations/v1/run_results.json"
    dbt=raw(f)
    add("CASE-03","data","build",[[r["unique_id"],r["status"]] for r in dbt["results"] if r["unique_id"].startswith("model.")],f)
    add("CASE-03","definition","dbt checks",dict(passed=sum(r["status"]=="pass" for r in dbt["results"]),version=dbt["metadata"]["dbt_version"],target="synthetic"),f)
    f="evidence/W12-T08/formal-context-v2-001/observations.json"
    opt=raw(f)["normal"]["source"]
    add("CASE-04","data","capacity",dict(baseline=opt["baseline"],budget=opt["budget"],choices=opt["options"]),f)
    add("CASE-04","definition","decision scope",dict(policy=opt["policy"],counter=opt["counterevidence"]["demand"]),f)
    f="evidence/SYS-T-AC12-P/witness-001/observations.json"
    act=raw(f)["ordinary"]
    add("CASE-05","data","order",dict(before=act["before"]["target"][:2],after=act["committed"]["target"][:2],read_only_rows=len(act["after_replay"]["receipts"]),source_operation=act["committed"]["receipts"][0][1]),f)
    add("CASE-05","definition","business scope",dict(target="W-100",permitted_scope="archived synthetic quantity observation only",team_transfer_grant=None),f)
    f="evidence/W12-T10/attempt-005/observations/RUN-17.json"
    v=raw(f)
    add("CASE-06","data","knowledge",dict(source=v["source_state"],operational_read=v["operational_read"]),f)
    f="evidence/W12-T10/attempt-005/observations/RUN-09.json"
    v=raw(f)
    add("CASE-06","definition","claim history",dict(older=v["older"],candidate=v["proposed"],prior_read=v["prior_read"]),f)
    db.executescript("""CREATE TABLE sources(domain,kind,name,body,pin,environment,role,live);
    CREATE TABLE aliases(task,domain,PRIMARY KEY(task,domain));""")
    db.executemany("INSERT INTO sources VALUES(?,?,?,?,?,?,?,?)",groups)
    tasks=raw(VERIFIED/"F11/input_v1/benchmark/dataset.json")["tasks"]
    for task in tasks:
        cases=task["case_id"] if isinstance(task["case_id"],list) else [task["case_id"]]
        db.executemany("INSERT INTO aliases VALUES(?,?)",[(task["id"],k) for k in cases])
    db.commit()
    return {k["id"]:(k["prompt"],k["case_id"] if isinstance(k["case_id"],list) else [k["case_id"]]) for k in tasks}

def packet(db,task,prompt,domains,arm):
    # Both access paths use the same tenant-local read policy and the same documents.
    # No model output is executed. Each request has a read-only, cold-start session.
    if arm=="baseline":
        return [],[],[]
    full=arm.startswith("D_")
    ontology=arm=="C_RAG_memory_ontology" or (full and arm!="D_no_ontology")
    by_graph=[v[0] for v in db.execute("SELECT domain FROM aliases WHERE task=? ORDER BY domain",(task,))]
    assert sorted(domains)==by_graph
    resolved=by_graph if ontology else sorted(domains)
    query="SELECT domain,kind,name,body,pin FROM sources WHERE environment='SIM' AND role='analyst' AND live=1 AND domain=? ORDER BY kind,name"
    # Keyed field lookup is the fixed retrieval configuration, always rechecking the scope.
    primary=[dict(domain=d,kind=k,name=n,body=b,pin=p) for d in resolved for d,k,n,b,p in db.execute(query,(d,))]
    data=[x for x in primary if x["kind"]=="data"]
    tagged=["retrieve:typed-key","ontology:registered-relations" if ontology else "catalog:typed-relations"]
    expanded=full and arm!="D_no_dynamic_gap"
    if expanded:
        data.extend(x for x in primary if x["kind"]=="definition")
        tagged.append("gap:resolved-definition")
    if full and arm!="D_no_alignment":
        data=sorted(data,key=lambda x:(x["domain"],x["kind"]))
        tagged.append("align:domain-and-grain")
    if full and arm!="D_no_evidence_check":
        for x in data:
            assert len(x["pin"])==64 and json.loads(x["body"]) is not None
        tagged.append("evidence:content-addressed-source")
    if full and arm!="D_no_freshness":
        for x in data:
            assert db.execute("SELECT COUNT(*) FROM sources WHERE domain=? AND name=? AND live=1 AND pin=?",(x["domain"],x["name"],x["pin"])).fetchone()==(1,)
        tagged.append("freshness:reopen-snapshot")
    parts=[]
    if arm not in ("A_RAG","D_no_memory"):
        # Each comparison uses identical initial history; no answer from another cell is present.
        parts.append("Session history: opened an isolated read-only SIM workspace.")
        tagged.append("memory:current-session")
    if full and arm!="D_no_sufficiency_scoring":
        parts.append("Coverage: "+str(len({x['domain'] for x in data}))+"/"+str(len(resolved))+" requested source domains. Enterprise evidence unknown.")
        tagged.append("sufficiency:observed-domain-coverage")
    if full and arm!="D_no_deterministic_validation":
        for x in data:
            if x["name"]=="monthly":
                rows=json.loads(x["body"])
                for month in sorted({v[0] for v in rows}):
                    q=[v for v in rows if v[0]==month]
                    parts.append(f"{month}: matched units/hours={sum(v[2] for v in q)/sum(v[3] for v in q):g}")
        tagged.append("validation:typed-packet")
    compact=full and arm!="D_no_compression"
    for x in data:
        body=json.dumps(json.loads(x["body"]),ensure_ascii=False,indent=None if compact else 1,separators=(",",":") if compact else None)
        parts.append(x["domain"]+" "+x["name"]+" "+body)
    return parts,[x["pin"] for x in data],tagged
