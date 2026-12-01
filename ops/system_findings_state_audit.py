"""Check FND-17 and FND-32 on the admitted release using durable local state and receipt readback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,now,read,ref,save
from system_trace_release import paths,SERVICE
from system_scoring_ac18 import encode,pin

SELF=Path(__file__).resolve()
SCRIPTS={"short":"tests/workflow/short_worker.py","budget":"tests/workflow/budget_ledger.py",
         "reconcile":"tests/execution/reconciliation.py","draft":"tests/ui/review_ops.py","audit":"tests/approval/source_gate.py"}


def audit_effect(home,out):
    sys.path.insert(0,str(home/"src"))
    from eaief.approval import ApprovalService,provision,digest
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    keys={r:Ed25519PrivateKey.generate() for r in ("requester","approver","executor")}
    dbfile=out/"source.sqlite"
    provision(dbfile,"SIM-A","source-one",3,7,{r:k.public_key().public_bytes_raw() for r,k in keys.items()})
    def bundle(operation):
        req=dict(operation=operation,tenant="SIM-A",subject="requester",target="source-one",environment="isolated-sim",
                 revision=7,epoch=3,purpose="bounded-test",effect="append-marker",params={"quantity":1})
        grant=dict(request=digest(req),expires=20,**{"from":5},signer="approver",subject="requester",delegate="executor",max_quantity=2)
        data=(req,grant,{"approval":digest(grant),"request":digest(req)})
        sig=[key.sign(rfc8785.dumps(v)) for key,v in zip(keys.values(),data)]
        return req,grant,dict(request_signature=sig[0],approval_signature=sig[1],dispatch_signature=sig[2])
    def snap(path):
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
            return dict(columns=[r[1] for r in db.execute("PRAGMA table_info(approval_audit)")],
                effects=db.execute("SELECT operation,target,request_sha256,approval_sha256,quantity FROM approval_effect ORDER BY operation").fetchall(),
                audit=db.execute("SELECT operation,request_sha256,approval_sha256,outcome FROM approval_audit ORDER BY seq").fetchall())
    def submit(values):
        request,grant,proof=values
        return ApprovalService(dbfile,clock=lambda:10).submit(request,grant,**proof)
    fresh=bundle("actual-local-marker");before=snap(dbfile)
    # A local storage fault stops only audit persistence, while the source itself still accepts normal transactions.
    with closing(sqlite3.connect(dbfile)) as db,db:
        db.execute("CREATE TRIGGER readonly_audit BEFORE INSERT ON approval_audit BEGIN SELECT RAISE(ABORT,'synthetic audit write unavailable'); END")
    refusal=submit(fresh);denied=snap(dbfile)
    assert refusal=="unavailable" and before==denied
    with closing(sqlite3.connect(dbfile)) as db,db:db.execute("DROP TRIGGER readonly_audit")
    successful=submit(fresh);after=snap(dbfile)
    assert successful=="committed" and len(after["effects"])==len(after["audit"])==1
    repeated=submit(fresh);final=snap(dbfile)
    assert repeated=="already-committed" and len(final["effects"])==1 and len(final["audit"])==2
    backup=out/"restored.sqlite"
    with closing(sqlite3.connect(dbfile)) as src,closing(sqlite3.connect(backup)) as target:src.backup(target)
    restored=snap(backup);assert restored==final
    assert set(final["columns"])=={"seq","tenant","operation","request_sha256","approval_sha256","outcome"}
    save(out/"native.json",dict(before=before,returned_on_storage_fault=refusal,after_fault=denied,after_recovery=after,after_repeat=final,
        restored=restored,same_source_digests=True,public_keys={r:k.public_key().public_bytes_raw().hex() for r,k in keys.items()},
        signed_receipts=[dict(role=r,signature=s.hex()) for r,s in zip(keys,fresh[2].values())],
        signed_request=fresh[0],signed_grant=fresh[1]))


def run(ver,tag):
    release,pkg=paths(ver);out=release/"findings-state-audit"/tag;out.mkdir(parents=True,exist_ok=False)
    ledger=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/ledger["path"]);assert book["reference_candidate"]==ref(pkg)
    selected=["W12-F17","W12-F32"];dag=ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"
    states={k:book["nodes"][k] for k in selected}
    assert all(not n["waiting_on"] and n["state"]=="READY" for n in states.values())
    upstream=["release-018/cards/run-001/knowledge/end.json","release-018/cards/run-001/knowledge-revisions/end.json",
              "release-018/cards/run-001/purpose-restore/end.json","release-018/regression/run-001/CASE-01/end.json","release-018/ac10/run-001/execution.json",
              "release-018/operations/repetitions.json","operations/015/workflow-readback.json"]
    historical=ROOT/"evidence/W02-T03/attempt-002";manifest=read(historical/"manifest.json")
    with ZipFile(pkg) as z:
        inv=json.loads(z.read("inventory.json"))
        matching={k:p for k,p in manifest["components"].items() if k.startswith("src/") and inv[k]==p}
        assert len(matching)==2
        index="evidence/admission/project-development/dispatch/"
        pointer=json.loads(z.read(index+"current.json"))
        dispatch=index+pointer["dispatch"]["path"]
    files=[*SCRIPTS.values(),"tests/ui/review_ops_browser.py",dispatch]
    save(out/"protocol.json",dict(registered_at=now(),revision="CR-F2-005",candidate=ref(pkg),ledger=ledger,runnable_nodes=states,
        cards={i:next(x["detail"] for x in read(dag)["nodes"] if x["id"]==i) for i in selected},
        exact_prior_component_bytes=matching,previous=[ref(BASE/path) for path in upstream],
        original_boundary=[ref(historical/"manifest.json"),*[ref(historical/k) for k in manifest["evidence"]]],
        previous_boundary_checks="Only unchanged packaged security and schema subcomponents carry the historical receiver/audit and refusal observations. New business paths get separate measured evidence.",
        tools=[ref(SELF),*[ref(ROOT/n) for n in files]],expected=dict(short=46,budget=54,
            reconciliation="Native readback, ambiguous handoff recovery, idempotent retries, approval-scoped compensation.",
            audit="Valid separately signed request fails atomically during audit write outage; cold restore preserves exact minimal checked metadata and unique effect. Recovered retry alone commits.",
            draft="Reference U05 review and plan authorization as original. Role-scoped knowledge, formal release, cold restore and withdrawal are separately bound in previously measured exact 018 runs.")))
    for n,p in manifest["evidence"].items():assert ref(historical/n)["sha256"]==p
    start=now();reg=ref(out/"protocol.json");save(out/"start.json",dict(registration=reg,candidate=ref(pkg),started_at=start))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="fnd1832-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        for f in files:
            target=home/f;target.parent.mkdir(parents=True,exist_ok=True)
            if not target.is_file():shutil.copyfile(ROOT/f,target)
            assert target.read_bytes()==(ROOT/f).read_bytes()
        t=Path(gettempdir()).resolve();pg=t/"eaief-dev-51fad9a6/core-pg/pgsql/bin";inputs=home/".runtime/verified"
        def fire(group):
            folder=out/group;folder.mkdir();begin=now();raw=folder/"raw"
            if group=="audit":
                raw.mkdir();args=[SELF,"audit",home,raw]
            elif group=="draft":
                args=[home/SCRIPTS[group],"U05",inputs,pg,t/"e3q11a/dbt/python.exe",t/"e3q11c/dbt/python.exe",sys.executable,t/"eaief_e2_reportviewer_packages",t/"eaief-e3-rdl-schema-1125",raw]
            else:args=[home/SCRIPTS[group],inputs,*([pg] if group!="budget" else []),raw]
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*args],cwd=ROOT,env=dict(os.environ,TEMP=str(t),TMP=str(t)),capture_output=True,timeout=1300)
            log=folder/"process.log";log.write_bytes(p.stdout+p.stderr)
            save(folder/"end.json",dict(registration=reg,candidate=ref(pkg),started_at=begin,ended_at=now(),code=p.returncode,
                files=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()]))
            return p.returncode
        with ThreadPoolExecutor(3) as pool:codes=dict(zip(SCRIPTS,pool.map(fire,SCRIPTS)))
    save(out/"execution.json",dict(registration=reg,candidate=ref(pkg),started_at=start,ended_at=now(),exit_codes=codes,
        groups={g:ref(out/g/"end.json") for g in SCRIPTS},review="pending"))
    if any(codes.values()):raise ValueError(codes)


if __name__=="__main__":
    if sys.argv[1]=="audit":audit_effect(*map(Path,sys.argv[2:]))
    else:run(*sys.argv[1:])

