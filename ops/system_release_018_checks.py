"""Run native analysis publication, gate/context observations and Inspector on the sealed 018 distribution."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE,ROOT,now,read,ref,save
from system_inspector import TESTS
from system_trace_release import SERVICE,paths

RELEASE,PKG=paths("018")
CARDS=ROOT/"baseline-revisions/CR-F2-005/tasks/session_cards.json"
DATA=ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json"
OLD=BASE/"acceptance/gates/run-001/registration.json"
INS=BASE/"inspector/run-001"
WITHDRAW=ROOT/"ops/system_context_withdrawal.py"
SELF=Path(__file__).resolve()


def trace_checks(home,raw):
    sys.path.insert(0,str(home/"src"))
    from eaief.audit.claims import ClaimTraceReader,SQLiteTraceStore
    from eaief.audit.trace_policy import APPLICATION_ID,REQUIRED_KINDS
    token=os.environ["EAIEF_TRACE_READ_TOKEN"]
    archive=raw/"analysis-trace.sqlite"
    task="CASE-01";identity="matched-rates"
    def observe(path,claim):
        return ClaimTraceReader(SQLiteTraceStore(path,token)).read(task,claim)
    result=observe(archive,identity)
    assert result==read(raw/"observations.json")[-1]["observed"]["verified_trace"]
    assert result["state"]=="verified" and len(result["origins"])==12 and {r["kind"] for r in result["origins"]}==REQUIRED_KINDS
    with closing(sqlite3.connect(archive.as_uri()+"?mode=ro",uri=True)) as db:
        assert db.execute("PRAGMA application_id").fetchone()[0]==APPLICATION_ID
        assert db.execute("SELECT count(*) FROM trace_authority WHERE task=?",(task,)).fetchone()==(1,)
        policy,signature,key=db.execute("SELECT p.document,p.signature,a.public_key FROM trace_policy p JOIN trace_authority a USING(tenant,task) WHERE p.task=? AND p.id=?",(task,identity)).fetchone()
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    Ed25519PublicKey.from_public_bytes(key).verify(signature,policy)
    assert json.loads(policy)["origins"]==result["origins"]
    negatives={}
    with TemporaryDirectory() as folder:
        copy=Path(folder)/"copy.sqlite"
        shutil.copyfile(archive,copy)
        with closing(sqlite3.connect(copy)) as db,db:
            doc=json.loads(db.execute("SELECT body FROM claim WHERE task=? AND id=?",(task,identity)).fetchone()[0])
            pending=dict(doc,id="pending-output")
            db.execute("INSERT INTO claim VALUES(?,?,?,?)",(doc["tenant"],task,pending["id"],json.dumps(pending)))
            db.execute("INSERT INTO claim_grant SELECT tenant,task,?,token_sha256,expires FROM claim_grant WHERE task=? AND id=?",(pending["id"],task,identity))
        try:observe(copy,pending["id"])
        except ValueError as e:negatives["unissued output"]=str(e)
        else:raise AssertionError("Missing per-output policy")
        for kind in ("evidence","contract","plan"):
            doc2=dict(doc,evidence=[r for r in doc["evidence"] if r["kind"]!=kind])
            with closing(sqlite3.connect(copy)) as db,db:
                db.execute("UPDATE claim SET body=? WHERE task=? AND id=?",(json.dumps(doc2),task,identity))
            try:observe(copy,identity)
            except ValueError as e:negatives[kind]=str(e)
            else:raise AssertionError("Missing "+kind)
    assert observe(archive,identity)==result
    save(raw.parent/"published-reader.json",dict(archive=ref(archive),authority_key=key.hex(),signature=signature.hex(),
        policy_sha256=sha256(policy).hexdigest(),origins=result["origins"],observed_on_private_copies=negatives,restored_complete=True))


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    assert ref(PKG)["sha256"]=="45c9d40a39c8b6f82a8bfd41e3c79bb7a24d7cdd1a905fd2fcd9ee834dc04b4d"
    assets=read(OLD)["assets"]
    for name,pin in assets.items():assert ref(ROOT/name)==pin
    assert (INS/"registered/system_inspector_channels.py").read_bytes()==(ROOT/"ops/system_inspector_channels.py").read_bytes()
    c={v["id"]:v for v in read(CARDS)["tasks"]}
    names=("CASE-01","CASE-02","A04","Gates","U04")
    plan=dict(revision="CR-F2-005",candidate=ref(PKG),revision_cards=ref(CARDS),registered_at=now(),impact=ref(RELEASE/"impact.json"),
        tasks=["W12-T05","W12-T06","W12-A04","W12-A06","W12-A08","W11-U04","W12-A17"],
        scopes=list(names),expected={
            "CASE-01":c["W12-T05"]["case_spec"],"CASE-02":c["W12-T06"]["case_spec"],
            "A04":read(BASE/"acceptance/context-withdrawal/run-001/registration.json")["expected"],
            "Gates":"Count every current fixed P/N/R assertion for AC06 and AC08; retain original calls and receiver observations",
            "U04":read(INS/"protocol.json")["expected"],
            "publication":"Normal CASE-01 entry creates task key before physical run; verify 12 origins across 9 kinds on managed record, reject pending and incomplete same-task records, re-read original"},
        raw_inputs=[ref(DATA),ref(OLD),ref(INS/"protocol.json")],entrypoints=[ref(SELF),ref(WITHDRAW),ref(Path(candidate_env.__file__)),
            *assets.values(),*[ref(INS/"registered"/(n+".py")) for n in (*TESTS,"system_inspector_channels")]],
        isolation="Exact package extracted and verified, distinct native authorities, local metadata/model/SQLite/Postgres and Chromium. Read tokens exist in memory only.")
    save(out/"protocol.json",plan);registration=ref(out/"protocol.json");opening=now()
    save(out/"start.json",dict(started_at=opening,registration=registration,candidate=ref(PKG)))
    tmp=Path(gettempdir()).resolve()
    with TemporaryDirectory(prefix="e318-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        for name,pin in assets.items():
            dest=home/name;dest.parent.mkdir(exist_ok=True,parents=True)
            if not dest.exists():shutil.copyfile(ROOT/name,dest)
            assert sha256(dest.read_bytes()).hexdigest()==pin["sha256"]
        ui=home/"tests/ui";ui.mkdir(parents=True,exist_ok=True)
        for name in TESTS:shutil.copyfile(INS/"registered"/(name+".py"),ui/(name+".py"))
        def run_group(group):
            folder=out/group;folder.mkdir();begin=now()
            env=dict(os.environ,TEMP=str(tmp),TMP=str(tmp))
            records=[]
            def call(label,*args):
                stamp=now()
                proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",*args],cwd=ROOT,env=env,capture_output=True,timeout=840)
                path=folder/(label+".log");path.write_bytes(proc.stdout+proc.stderr)
                records.append(dict(label=label,started_at=stamp,ended_at=now(),exit_code=proc.returncode,log=ref(path)))
                if proc.returncode:raise ValueError(str(ref(path)))
            try:
                raw=folder/"raw"
                if group.startswith("CASE"):
                    env["EAIEF_TRACE_READ_TOKEN"]=secrets.token_urlsafe(32)
                    call("product",home/"integrations/20261130/analysis-cases/run.py",group,raw)
                    rows=read(raw/"observations.json");manifest=read(raw/"manifest.json")
                    assert [r["step"] for r in rows]==[s["run_id"] for s in plan["expected"][group]["steps"]]
                    assert all(r["observed"] for r in rows) and len(rows)==manifest["steps"]==21
                    for name,pin in manifest["raw"].items():assert ref(raw/name)["sha256"]==pin
                    if group=="CASE-01":call("reader",SELF,"reader",home,raw)
                    summary=dict(steps=len(rows),branches=manifest["branches"])
                elif group=="A04":
                    raw.mkdir()
                    call("withdrawal",WITHDRAW,home,raw,DATA)
                    obs=read(raw/"observations.json")
                    assert set(obs["old_context"])=={"reopen","deliver"} and obs["received_before"]==obs["received_after"]==1
                    assert obs["original_history"][0]==obs["history_after"][0] and all(not v[0] for v in obs["source_rows"])
                    summary=dict(case="T-AC04-N",recalculation=obs["task_recalculation"],reopen_delivery="refused")
                elif group=="Gates":
                    call("native",home/read(OLD)["entry"],raw)
                    checks=read(raw/"checks.json")
                    assert checks and all(r["passed"] and r["expected"]==r["actual"] for r in checks)
                    covered=Counter(r["case"] for r in checks)
                    assert all("T-AC"+n+"-"+side in covered for n in ("06","08") for side in "PNR")
                    summary=dict(case_count=covered)
                else:
                    product=home/"_u04_product"
                    try:call("primary",ui/"context_inspector.py",product,sys.executable)
                    finally:
                        if product.is_dir():shutil.copytree(product,folder/"primary")
                    call("fresh",ui/"review_context_inspector.py",folder/"fresh",product/"manifest.json")
                    call("delta",ui/"context_inspector_deltas.py",folder/"delta")
                    channels=folder/"channels";channels.mkdir()
                    call("channels",INS/"registered/system_inspector_channels.py",home,channels,sys.executable)
                    m=read(folder/"primary/manifest.json");fresh=read(folder/"fresh/review.json")["checks"]
                    delta=read(folder/"delta/observations.json")["native_deltas"]
                    parity=read(channels/"api-cli-parity.json")
                    roles={role:sum(map(len,r.get("pages",[]))) for role,r in parity.items()}
                    assert m["all_passed"] and all(fresh.values()) and roles==plan["expected"][group]["roles"]
                    assert delta==dict(previous=1,current=2,added=0,removed=1,replaced=1)
                    summary=dict(primary=m["checks"],secondary=len(fresh),roles=roles,deltas=delta)
                status="OBSERVED"
            except Exception as e:
                status="ERROR";summary={"error":str(e)}
            result=dict(started_at=begin,ended_at=now(),state=status,summary=summary,processes=records,registration=registration,
                files=[ref(f) for f in sorted(folder.rglob("*")) if f.is_file()])
            save(folder/"end.json",result);return status
        with ThreadPoolExecutor(3) as pool:states=dict(zip(names,pool.map(run_group,names)))
    save(out/"execution.json",dict(registration=registration,candidate=ref(PKG),started_at=opening,ended_at=now(),
        states=states,groups={n:ref(out/n/"end.json") for n in states},independent_review="pending"))
    if set(states.values())!={"OBSERVED"}:raise ValueError(states)

if __name__=="__main__":
    if sys.argv[1]=="reader":trace_checks(*map(Path,sys.argv[2:]))
    else:run(RELEASE/"regression"/sys.argv[1])

