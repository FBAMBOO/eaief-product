"""Compare each normal product profile with the independent committed 48-template oracle."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from eaief.gates.profiles import ProfileGate,PINS,encoded,sha


def run(inputs,out):
    out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(inputs/"F11/f1/p04"))
    import run as fixture
    import gate as frozen
    checks=[]
    def check(name,seen,want):
        checks.append(dict(case=name,expected=want,actual=seen,passed=want==seen))
        if seen!=want:raise AssertionError(checks[-1])
    auth, result = out/"authority.sqlite",out/"reports.sqlite"
    now=[100]
    token="fixture-profile-reader"
    port=ProfileGate(inputs,auth,result,token=token,clock=lambda:now[0])
    oracle=ROOT/"evidence/X-SCOPE-W05-T02/independent-protocol/profiles.json"
    commitment=json.loads((oracle.parent/"commitment.json").read_bytes())
    check("committed independent minimums",sha256(oracle.read_bytes()).hexdigest(),commitment["expected_sha256"])
    endpoint=sqlite3.connect(auth,isolation_level=None)
    endpoint.executescript((ROOT/"src/eaief/gates/profiles/authority.sql").read_text())
    def store(doc):
        b=doc["binding"]
        key=(b["tenant"],b["subject"],b["task"],b["stage"])
        endpoint.execute("""INSERT INTO task_specs VALUES(?,?,?,?,1,?) ON CONFLICT(tenant,subject,task,stage)
                         DO UPDATE SET serial=serial+1,document=excluded.document""",(*key,encoded(doc)))
        endpoint.execute("INSERT OR IGNORE INTO grants VALUES(?,?,?,?,?,1,99999)",(sha(token),*key))
    def read(doc,**kw):
        b=doc["binding"]
        return port.evaluate(b["task"],b["stage"],**kw)
    def source(cap,stage,task=None):
        binding=frozen.Binding(task=task or cap,stage=stage)
        env=fixture.fixture([cap],stage,dict.fromkeys(frozen.DIMENSIONS,3),binding)
        return {k:v for k,v in env.items() if k not in ("registry","binding")}|{"binding":asdict(binding)}
    def att(doc,rule):
        return {"binding":doc["binding"],"author":"discoverer","validator":"policy-source","verified":True,"rule":rule}
    def extra(doc,rid,**overrides):
        base=deepcopy(next(iter(frozen.select(port.registry,doc["caps"],doc["binding"]["stage"]).values())))
        base.update(id=rid,origin="dynamic",dependencies=[],alternatives=[],condition={"op":"const","value":True},**overrides)
        base["source_constraints"]["field"]=rid
        return base
    for item in json.loads(oracle.read_bytes()):
        cap,stage=item["capability"],item["stage"]
        doc=source(cap,stage)
        floor=frozen.select(port.registry,[cap],stage)
        store(doc); initial=read(doc)
        check(item["profile"]+"/expected floor",sorted(initial["results"]),item["minimum_ids"])
        check(item["profile"]+"/clean",initial["decision"],"Ready")
        check(item["profile"]+"/risk maximum",initial["risk"],3)
        for key in item["hard"]:
            check(item["profile"]+"/cannot remove/"+key,read(doc,proposal=[v for k,v in floor.items() if k!=key])["decision"],"Blocked")
            removed=deepcopy(doc);removed["evidence"].pop(key)
            store(removed)
            observed=read(removed)
            check(item["profile"]+"/absent evidence/"+key,observed["decision"],"Blocked")
            check(item["profile"]+"/durable gap/"+key,key in {g["requirement"] for g in observed["gaps"]},True)
            store(doc)
        check(item["profile"]+"/empty floor",read(doc,proposal=[])["decision"],"Blocked")
        check(item["profile"]+"/unverified model",read(doc,model_ids=["model-only"])["decision"],"Blocked")
        rule=extra(doc,"supplement")
        doc["obligations"]={"supplement":att(doc,rule)}
        store(doc)
        check(item["profile"]+"/durable addition without proposal",read(doc)["decision"],"Blocked")
        doc["evidence"]["supplement"]=[fixture.proof(rule,frozen.Binding(**doc["binding"]),i) for i in range(rule["evidence_rule"]["min_independent_roots"])]
        store(doc);new=read(doc)
        check(item["profile"]+"/new evidence",[new["decision"],new["reopened"]],["Ready",True])
    doc=source("CAP-03","G1","edges")
    rule=extra(doc,"new")
    def decision_case(label,newrule,decision,reason=None):
        v=deepcopy(doc);v["obligations"]={"new":att(v,newrule)}
        store(v);output=read(v)
        check(label,output["decision"],decision)
        if reason:check(label+" reason",output["reason"],reason)
    decision_case("cycle",rule|{"dependencies":["new"]},"Blocked","dependency_cycle")
    decision_case("unresolved alternative",rule|{"alternatives":[["absent"]]},"Blocked","unresolved_dependency")
    decision_case("empty alternative",rule|{"alternatives":[[]]},"Blocked","unresolved_dependency")
    decision_case("ternary unknown",rule|{"condition":{"op":"exists","path":"no-authority"}},"Blocked")
    v=deepcopy(doc);v["vector"]["impact"]=None;store(v)
    check("unobservable risk most restrictive",read(v)["risk"],3)
    soft=rule|{"level":"soft","soft_waiver_rule_ref":"soft-grant"}
    v=deepcopy(doc);v["obligations"]={"new":att(v,soft)}
    v["waivers"]=[dict(id="one",requirement="new",rule="soft-grant",binding=doc["binding"],issuer="M10",expires=101,reversible=True,owner="human",assumption="fixture deadline")]
    store(v);check("scoped waiver",read(v)["decision"],"Conditional")
    now[0]=101;check("waiver exact expiry",read(v)["decision"],"Blocked")
    now[0]=100
    v["waivers"][0]["binding"]=dict(doc["binding"],revision=True)
    store(v);check("boolean waiver revision","Blocked",read(v)["decision"])
    forged=source("CAP-05","G4","approval-typing")
    forged["facts"]["issued_approval"]["task_revision"]=True
    store(forged);check("untyped approval subject",read(forged)["decision"],"Blocked")
    v=source("CAP-02","G1","typed-floor")
    floors=deepcopy(list(frozen.select(port.registry,v["caps"],"G1").values()))
    next(r for r in floors if r["evidence_rule"]["min_independent_roots"]==1)["evidence_rule"]["min_independent_roots"]=True
    store(v);check("typed proposed floor",read(v,proposal=floors)["decision"],"Blocked")
    v=source("CAP-03","G7","typed-exemption")
    v["facts"]["learning_requested"]=False
    v["na_grant"]=dict(binding=dict(v["binding"],revision=1.0),issuer="M10",reason="not requested",expires=110)
    store(v);check("typed exemption",read(v)["decision"],"Blocked")
    budget=dict(calls=3,tokens=5,cost=4,bytes=12,duration=5)
    def probe_doc(task):
        d=source("CAP-02","G1",task)
        rid=next(iter(d["evidence"]));d["evidence"].pop(rid)
        def candidate(i):
            return dict(source="catalog-A",tenant="SIM-A",scope=d["binding"]["scope"],op="discover",permit="permit",
                        query=f"local {i}",fields=["metadata"],targets=[rid],bounds=dict(calls=1,tokens=1,cost=1,bytes=3,duration=1),risk_reduction=2)
        d["probe"]=dict(candidates=[candidate(i) for i in (1,2,3)],max_rounds=4,no_progress=2,deadline=5,budget=budget)
        return d,rid
    for name,want,update in (("idle","no_progress",{}),("cap","budget",{"budget":budget|{"calls":0}}),
            ("time","deadline",{"deadline":0}),("rounds","max_rounds",{"max_rounds":0}),("cancel","cancel",{"signal":"cancel"}),
            ("empty","no_source",{"candidates":[]})):
        v,rid=probe_doc(name);v["probe"].update(update);store(v)
        event=port.enrich(name,"G1");check(name+" gate stop",event["reason"],want)
        if name=="idle":
            check("real probes reserved",event["used"]["calls"],2)
            later=ProfileGate(inputs,auth,result,token=token,clock=lambda:100).enrich(name,"G1")
            check("restart reservation",later["used"],event["used"]);check("no second read",later["reads"],[])
    v,rid=probe_doc("observed")
    endpoint.execute("INSERT INTO probe_observations VALUES(?,?,?,?,?,?,?,?,?)",("SIM-A","analyst-A","observed",v["binding"]["scope"],"policy-1","snapshot-1","catalog-A","local 1",rid))
    store(v);seen=port.enrich("observed","G1")
    check("native source observation",seen["reads"][0]["count"],1)
    check("metadata alone cannot satisfy gate",read(v)["decision"],"Blocked")
    v["policy"]="deny";store(v);check("blocked policy no outward probe",port.enrich("observed","G1")["reads"],[])
    endpoint.execute("UPDATE grants SET enabled=0 WHERE task='observed'")
    try:read(v)
    except PermissionError:check("revoked session refuses stored report",True,True)
    else:check("revoked session refuses stored report",False,True)
    with closing(sqlite3.connect(result.as_uri()+"?mode=ro",uri=True)) as actual:
        check("durable per-stage reports",actual.execute("SELECT count(DISTINCT context) FROM reports").fetchone()[0]>=48,True)
        check("durable stop trace",actual.execute("SELECT count(*) FROM probes").fetchone()[0],9)
        check("all charged reads accounted",actual.execute("SELECT count(*) FROM reserves").fetchone()[0],3)
    endpoint.close()
    (out/"checks.jsonl").write_text("".join(json.dumps(i)+"\n" for i in checks),encoding="utf8")
    pin=lambda p:sha256(p.read_bytes()).hexdigest()
    key="W05-T02"
    card=next(c for c in json.loads((inputs/"plan/dispatch/dag.json").read_bytes())["nodes"] if c["id"]==key)
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    head=json.loads((dispatch/"current.json").read_bytes())
    current=json.loads((dispatch/head["registry"]["path"]).read_bytes())["records"]
    upstream={dep:current[dep]["subject_sha256"] for dep in card["deps"]}
    implementation=["src/eaief/gates/profiles/__init__.py","src/eaief/gates/profiles/authority.sql","tests/gates/profiles.py"]
    m=dict(node_id=key,producer_id="Codex /root/core",prepared_at=datetime.now(timezone.utc).isoformat(),
           sources={name:pin(ROOT/name) for name in implementation},inputs=PINS,upstream=upstream,oracle=pin(oracle),
           counts={"templates":48,"checks":len(checks)},raw={p.name:pin(p) for p in out.iterdir()},
           scope="Local delegated TaskSpec and independently writable SQLite evidence/policy; frozen six-capability eight-stage profiles; five budget units; no organizational or site authority.")
    (out/"manifest.json").write_text(json.dumps(m,indent=2)+"\n",encoding="utf8")
    print(key,len(checks),pin(out/"manifest.json"))
if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))

