"""Read the actual CASE-01 analytical claim through the same-build role-scoped trace reader."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,PKG,CASES,now,read,ref,save

CASE=BASE/"cases/W12-T05/attempt-001"
RAW=CASE/"raw/observations.json"
GROUPS=("source","evidence","contract","policy","plan","tool","artifact","context","validation")


def worker(home,out):
    sys.path.insert(0,str(home/"src"))
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from eaief.audit.claims import ClaimTraceReader,SQLiteTraceStore
    run={x["step"]:x["observed"] for x in read(RAW)}
    def digest(value):return sha256(rfc8785.dumps(value)).hexdigest()
    first=run["RUN-12"];revised=run["RUN-18"]["revised"]
    observed=run["RUN-19"];plan=run["RUN-14"];tool=run["RUN-16"]
    water=run["RUN-04"]["watermark"]
    assert water==tool["watermark"]==observed["source_observation"]["watermark"]==observed["original_artifact"]["watermark"]
    assert plan["digest"]==tool["plan_digest"]==observed["original_artifact"]["plan_digest"]==run["RUN-15"]["reopened"]
    assert tool["rows"]==observed["original_artifact"]["rows"]==observed["source_observation"]["rows"]
    assert observed["validation"]["differences"]==[] and observed["validation"]["validation"]["status"]=="pass"
    signatures=observed["signed"]
    assert signatures["artifact"]["key"]!=signatures["readback"]["key"]
    for label,k in (("original_artifact","artifact"),("source_observation","readback")):
        envelope=signatures[k]
        assert observed[label]==envelope["document"]
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(envelope["key"])).verify(bytes.fromhex(envelope["signature"]),rfc8785.dumps(envelope["document"]))
    for current in (first,revised):
        assert digest(current["receiver"]["body"])==current["receiver"]["sha256"]==current["receipt"]["body_sha256"]
    assert revised["reference"]["revision"]==2 and first["reference"]["revision"]==1
    assert run["RUN-18"]["prior_invalidated"]["error"]=="PermissionError"
    root=out/"trace.sqlite";tenant="site_east";task="CASE-01";claim_id="matched-rates"
    token=secrets.token_urlsafe(32);token_sha=sha256(token.encode()).hexdigest()
    reader=ClaimTraceReader(SQLiteTraceStore(root,token))
    def get():return reader.read(task,claim_id)
    locators=[]
    origins=[]
    with closing(sqlite3.connect(root,isolation_level=None)) as db:
        db.executescript((home/"src/eaief/audit/claim_archive.sql").read_text("utf8"))
        def origin(kind,key,revision,issuer,body,path):
            r=dict(tenant=tenant,kind=kind,id=key,revision=revision,producer=issuer,sha256=digest(body))
            db.execute("INSERT INTO origin VALUES(?,?,?,?,?,?)",(tenant,kind,key,revision,issuer,rfc8785.dumps(body)))
            db.execute("INSERT INTO origin_grant VALUES(?,?,?,?,?,unixepoch()+900)",(tenant,kind,key,revision,token_sha))
            locators.append(dict(ref=r,path=path));origins.append(r)
        # Issuers, versioned documents and digests are checked against distinct origin stages from the same observed task.
        origin("source","matched-source",1,observed["source_observation"]["issuer"],observed["source_observation"],["RUN-19","source_observation"])
        origin("artifact",claim_id,1,observed["original_artifact"]["issuer"],observed["original_artifact"],["RUN-19","original_artifact"])
        validation=observed["validation"]["validation"]
        origin("validation",validation["id"],validation["revision"],validation["producer_ref"],validation,["RUN-19","validation","validation"])
        policy=run["RUN-11"]["current"]
        origin("policy",policy["receipt_id"],policy["source_revision"],"G2/CASE-01",policy,["RUN-11","current"])
        origin("plan",plan["reference"]["id"],plan["reference"]["revision"],"Planner/CASE-01",plan,["RUN-14"])
        origin("tool",tool["sql_sha256"],1,"query/CASE-01",tool,["RUN-16"])
        for index,c in enumerate(first["tools"]):
            if c["id"] not in plan["capabilities"]:continue
            assert digest(c)==plan["capabilities"][c["id"]]["digest"]
            origin("contract",c["id"],c["revision"],c["producer_ref"],c,["RUN-12","tools",index])
        for stage,current in ((["RUN-12"],first),(["RUN-18","revised"],revised)):
            revision=current["reference"]["revision"]
            origin("context",current["reference"]["id"],revision,current["context"]["producer_ref"],current["context"],[*stage,"context"])
            origin("evidence","scoped-facts",revision,current["context"]["producer_ref"],current["evidence"],[*stage,"evidence"])
        def replace(refs,**extra):
            value=dict(task=task,tenant=tenant,id=claim_id,evidence=refs,**extra)
            db.execute("INSERT OR REPLACE INTO claim VALUES(?,?,?,?)",(tenant,task,claim_id,rfc8785.dumps(value)))
            return value
        def read_state():
            try:return get()
            except ValueError as err:return dict(state="rejected",reason=str(err))
        db.execute("INSERT INTO claim_grant VALUES(?,?,?,?,unixepoch()+900)",(tenant,task,claim_id,token_sha))
        original=replace(origins)
        assert set(r["kind"] for r in origins)==set(GROUPS)
        full=get()
        assert full["state"]=="verified" and full["origins"]==origins and full["internal_model_tokens"] is None and full["internal_model_messages"] is None
        assert ClaimTraceReader(SQLiteTraceStore(root,secrets.token_urlsafe(24))).read(task,claim_id)=={"state":"unknown"}
        cases=[]
        def measure(name,refs,want,**extra):
            given=replace(refs,**extra);ans=read_state()
            ok=ans["state"] in want and (not extra or ans.get("internal_model_tokens") is None)
            cases.append(dict(case=name,input=given,actual=ans,allowed_states=want,met=ok))
        changed=deepcopy(origins);changed[0]["sha256"]=digest({"retired":True})
        measure("archived source digest mismatch",changed,["rejected","unknown"])
        missing=deepcopy(origins);missing[0].pop("producer")
        measure("origin producer missing",missing,["rejected","unknown"])
        for kind in ("policy","tool","evidence","contract","plan"):
            measure("analytical claim omits "+kind,[r for r in origins if r["kind"]!=kind],["rejected","unknown"])
        measure("unobserved interior metric",origins,["verified"],internal_model_tokens=123)
        older=next(r for r in origins if r["kind"]=="context" and r["revision"]==1)
        mismatch=deepcopy(origins)
        wrong=next(r for r in mismatch if r["kind"]=="context" and r["revision"]==2)
        wrong["sha256"]=older["sha256"]
        measure("old context digest with newer revision",mismatch,["rejected","unknown"])
        replace(origins)
        db.execute("UPDATE origin_grant SET expires=0 WHERE kind='policy'")
        unavailable=get();assert unavailable=={"state":"unknown"}
        db.execute("UPDATE origin_grant SET expires=unixepoch()+900 WHERE kind='policy'")
        assert get()==full
    save(out/"observations.json",dict(authorized=full,original=original,origin_locators=locators,source_trace=ref(RAW),
        public_signature_checks=["artifact","readback"],wrong_grant={"state":"unknown"},expired_one_origin=unavailable,restored=full,
        cases=cases,absent_types_returning_verified=[c["case"] for c in cases if not c["met"]]))


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    assert read(CASE/"registration.json")["candidate"]==ref(PKG)
    cards=next(n["detail"] for n in read(CASES)["nodes"] if n["id"]=="W12-A17")
    (out/"driver.py").write_bytes(Path(__file__).read_bytes())
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(PKG),registered_at=now(),task=cards["id"],criteria=cards["system_cases"],
         driver=ref(out/"driver.py"),dataset=ref(RAW),registered_source=ref(CASE/"registration.json"),raw_source_index=ref(CASE/"end.json"),
         contract="Exact approved CASE-01 changed context, publisher artifact, independent readback and two signatures; typed contracts must match packet. A complete claim must resolve all nine applicable origin kinds. An incomplete required graph must not report verified. Missing or restricted read is unknown; malformed identity, conflicting hashes and incomplete required classes are rejected or unknown. Reinstatement allows exact recovery. No action execution.",
         requirements=list(GROUPS),data_origin="SYNTHETIC",supersedes_failed_attempts=[ref(p) for p in sorted(out.parent.glob("run-*/failure.json"))]))
    registration=ref(out/"protocol.json");started=now()
    save(out/"start.json",dict(registration=registration,started_at=started,candidate=ref(PKG)))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    try:
        with TemporaryDirectory(prefix="a17r2-") as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
            p=subprocess.run([Path(gettempdir())/"e3q11a/service/python.exe","-I","-B","-X","utf8",__file__,"child",home,out],
                cwd=ROOT,capture_output=True,timeout=100)
            (out/"worker.log").write_bytes(p.stdout+p.stderr);p.check_returncode()
        r=read(out/"observations.json")
        save(out/"execution.json",dict(registration=registration,candidate=ref(PKG),started_at=started,ended_at=now(),
             observations=len(r["cases"]),complete_origins=len(r["origin_locators"]),unmet=r["absent_types_returning_verified"],
             raw=[ref(p) for p in sorted(out.iterdir()) if p.is_file()]))
    except Exception as e:
        save(out/"failure.json",dict(registration=registration,ended_at=now(),error=str(e)));raise


if __name__=="__main__":
    if sys.argv[1]=="child":worker(Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve())
    else:run(BASE/"trace-acceptance"/sys.argv[1])
