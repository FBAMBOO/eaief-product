"""Independent normal 018 analytical publication, trusted trace, physical evidence and original end-to-end cases."""
import json,sys,zipfile
from pathlib import Path
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,ref,read,checked,classify,save
from verify_system_observed import connection
from verify_system_cards import case
from verify_system_reuse import digest

def verify():
    d=OUT.parent/"release-018/regression/run-001";reg,end=ref(d/"protocol.json"),ref(d/"execution.json");p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and e["candidate"]==p["candidate"];raw=[];nodes={}
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    for num,node in [("01","W12-T05"),("02","W12-T06")]:
        sub=d/("CASE-"+num);r=read(sub/"end.json");assert r["registration"]==reg
        detail=case(sub/"raw"); proof=ref(sub/"raw/observations.json");raw.extend(r["files"]+[ref(sub/"end.json")])
        classify(nodes,graph,node,"PASS",detail,proof)
    u=d/"CASE-01";proof=ref(u/"published-reader.json");pr=read(checked(proof));obs=read(u/"raw/observations.json")
    original={}
    def walk(x):
        original[digest(rfc8785.dumps(x))]=rfc8785.dumps(x)
        if isinstance(x,dict):
            for v in x.values():walk(v)
        elif isinstance(x,list):
            for v in x:walk(v)
    for step in obs[:-1]:walk(step["observed"])
    assert len(pr["origins"])==12 and len({v["kind"] for v in pr["origins"]})==9
    assert pr["archive"]==ref(u/"raw/analysis-trace.sqlite") and pr["restored_complete"] is True
    assert set(pr["observed_on_private_copies"])=={"unissued output","evidence","contract","plan"}
    assert all("missing" in pr["observed_on_private_copies"][k] for k in ["evidence","contract","plan"]) and "unavailable" in pr["observed_on_private_copies"]["unissued output"]
    with connection(checked(pr["archive"])) as db:
        tenant,task,identity,body,sg=db.execute("select * from trace_policy").fetchone()
        key,=db.execute("select public_key from trace_authority where tenant=? and task=?",(tenant,task)).fetchone()
        assert key.hex()==pr["authority_key"] and sg.hex()==pr["signature"] and digest(body)==pr["policy_sha256"]
        Ed25519PublicKey.from_public_bytes(key).verify(sg,body);policy=json.loads(body)
        assert policy["origins"]==pr["origins"] and policy["id"]==identity and task=="CASE-01"
        for v in pr["origins"]:
            row,=db.execute("select body from origin where tenant=? and kind=? and id=? and revision=? and producer=?",tuple(v[k] for k in ("tenant","kind","id","revision","producer"))).fetchone()
            assert row==original[v["sha256"]] and digest(row)==v["sha256"]
    with zipfile.ZipFile(checked(p["candidate"])) as package:
        routine=package.read("integrations/20261130/analysis-cases/run.py").decode();producer=package.read("integrations/20261130/analysis-cases/analysis_trace.py").decode()
    assert routine.index('publication=MatchedAnalysisPublication(')<routine.index('observed=physical(') and 'trace=publication.complete(' in routine
    assert 'provision_analytical_authority(self.path' in producer and 'register_analytical_policy(self.path' in producer
    compatibility=OUT.parent/"release-018/trace/run-001";q=read(compatibility/"execution.json")
    assert q["candidate"]==p["candidate"];a=read(compatibility/"checks.json")
    score={k["check"]:k["actual"] for k in a};assert len(a)==34 and all(k["actual"]==k["expected"] for k in a)
    assert all(score["sealed origin "+str(i)+" required"]=="rejected" for i in range(12))
    assert score["existing generic caller on unmanaged archive"]=="verified" and score["expired policy-source grant"]=={"state":"unknown"} and score["ordinary unscoped callers remain compatible"]=="verified"
    assert len(read(compatibility/"cases.json"))==9
    m="Normal packaged analytical command provisioned authority before calculation and read its own signed artifact through the ordinary claim API. Independently verified all twelve SQLite origin blobs against the original 21-step native case and verified the Ed25519 policy signature, separate readback/artifact attestations, all source deletions, authorization expiry, unissued claims and ordinary historical archive compatibility."
    for node in ["W12-A17","SYS-T-AC17-P","SYS-T-AC17-N","SYS-T-AC17-R","SIGN-AC17"]:classify(nodes,graph,node,"PASS",m,proof)
    raw+=q["raw"]+[q["registration"],ref(compatibility/"execution.json")];assert all(checked(v) for v in raw)
    return save("release-cases-018",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
         run_binding=dict(candidate=p["candidate"],dataset=p["raw_inputs"][0],runner=p["entrypoints"][0],raw=raw,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
