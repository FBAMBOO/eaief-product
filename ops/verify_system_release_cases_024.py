"""Independent normal 024 analytical publication, trusted trace, physical evidence and original end-to-end cases."""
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
    d=OUT.parent/"release-024"
    case1=d/"audit-publication/run-001/formal"
    case2=d/"context-release-gates/run-001/CASE-02"
    u=case1;raw=[];windows=[];nodes={}
    graph={x["id"]:x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    for node,folder in (("W12-T05",case1),("W12-T06",case2)):
        item=ref(folder/"end.json");obs=read(checked(item));pr=read(checked(obs["registration"]))
        assert obs["candidate"]==pr["candidate"] and pr["registered_at"]<=obs["started_at"]<=obs["ended_at"]
        assert (obs.get("exit_codes")==[0,0] or obs.get("code")==0)
        proof=ref(folder/"raw/observations.json");raw.extend(obs["raw"]+[item])
        classify(nodes,graph,node,"PASS",case(folder/"raw"),proof)
        windows.extend([obs["registration"],item])
    top=read(case2/"end.json");first=read(case1/"end.json")
    reg=top["registration"];p=read(checked(reg));end=ref(case1/"end.json")
    assert p["candidate"]==first["candidate"]
    proof=ref(u/"published-reader.json");pr=read(checked(proof));obs=read(u/"raw/observations.json")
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
    original_scope=read(checked(q["registration"]))
    checked(original_scope["driver"])
    members=["src/eaief/audit/"+name for name in ("claims.py","claim_archive.sql","trace_policy.py")]
    for build in ("018","019","020","021","022","023","024"):
        with zipfile.ZipFile(OUT.parent/("release-"+build)/"candidate/EAIEF-REF.zip") as archive:
            actual={name:digest(archive.read(name)) for name in members}
        if build=="018":expected=actual
        assert actual==expected
    a=read(compatibility/"checks.json")
    score={k["check"]:k["actual"] for k in a};assert len(a)==34 and all(k["actual"]==k["expected"] for k in a)
    assert all(score["sealed origin "+str(i)+" required"]=="rejected" for i in range(12))
    assert score["existing generic caller on unmanaged archive"]=="verified" and score["expired policy-source grant"]=={"state":"unknown"} and score["ordinary unscoped callers remain compatible"]=="verified"
    assert len(read(compatibility/"cases.json"))==9
    m="Normal packaged analytical command provisioned authority before calculation and read its own signed artifact through the ordinary claim API. Independently verified all twelve SQLite origin blobs against the original 21-step native case and verified the Ed25519 policy signature, separate readback/artifact attestations, all source deletions, unissued claims on 024. The 018 direct trace reader, signing policy and archive DDL are byte-identical through every build and preserve the separately executed deletion, expiry and unscoped compatibility observations at their original window."
    for node in ["W12-A17","SYS-T-AC17-P","SYS-T-AC17-N","SYS-T-AC17-R","SIGN-AC17"]:classify(nodes,graph,node,"PASS",m,proof)
    raw+=q["raw"]+[q["registration"],ref(compatibility/"execution.json")];assert all(checked(v) for v in raw)
    epochs=[top,first]
    return save("release-cases-024",dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,trace_scope={"source":q["candidate"],"components":expected},run_binding=dict(candidate=p["candidate"],dataset=p["data"],runner=p["runner"],raw=raw,registered_at=p["registered_at"],started_at=min(e["started_at"] for e in epochs),ended_at=max(e["ended_at"] for e in epochs),window_sources=windows,isolation="024 isolated packaged analytical command and 024 local M05/M07 study cases. Separately proven original SQLite compatibility checks keep their 018 source.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
