"""Run the current native audit fixture from its registered source or an isolated package."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_trace_release import paths,SERVICE
from system_source_acceptance import ROOT,BASE,ref,save,read,now
OLD,PREV=paths("020");NEW,PKG=paths("021")
SQL="src/eaief/audit/001_transactional_events.sql";MODULE="src/eaief/audit/retention.py"
FIXTURE="tests/audit/marker_retention.py"
SELF=Path(__file__).resolve()

def run(ver,attempt):
    dev=ver=="dev";pkg=PREV if dev else PKG
    out=NEW/("development" if dev else "audit-retention")/attempt;out.mkdir(parents=True)
    save(out/"protocol.json",dict(revision="CR-F2-005",started_registration=now(),registered_at=now(),candidate=ref(pkg) if not dev else None,base=ref(PREV),node="W12-F32",
        change=[ref(ROOT/SQL),ref(ROOT/MODULE)],test=ref(ROOT/FIXTURE),runner=ref(SELF),old_missing=ref(OLD/"audit-expiry/run-001/execution.json"),
        expected="Retain within deadline; remove expired acknowledged payload; hide expired or unbound material before compaction, independently signed receipt preserved; upgrades, independent PostgreSQL backup restore, concurrent retries and authority scope covered. Exercise original native audit/short workflow regressions." ))
    reg=ref(out/"protocol.json");start=now();save(out/"start.json",dict(registered=reg,candidate=ref(pkg) if not dev else None,started_at=start))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="expiry-qa-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        if dev:
            for name in (SQL,MODULE):(home/name).write_bytes((ROOT/name).read_bytes())
        with ZipFile(PREV) as z:(home/"old_schema.sql").write_bytes(z.read(SQL))
        to_copy=[FIXTURE,"tests/audit/transaction_replay.py","tests/workflow/short_worker.py"]
        for name in to_copy:
            dest=home/name;dest.parent.mkdir(exist_ok=True,parents=True)
            if not dest.exists():dest.write_bytes((ROOT/name).read_bytes())
            assert dest.read_bytes()==(ROOT/name).read_bytes()
        tt=Path(gettempdir()).resolve();pg=tt/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
        env={**os.environ,"TMP":str(tt),"TEMP":str(tt),"PATH":str(pg)+os.pathsep+os.environ["PATH"]}
        args={"retention":[home/FIXTURE,home/"old_schema.sql",pg,out/"raw"],
              "original_audit":[home/to_copy[1],home/".runtime/verified",pg,out/"original-audit"],
              "short_workflow":[home/to_copy[2],home/".runtime/verified",pg,out/"short-workflow"]}
        def invoke(item):
            k,a=item;p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*a],cwd=ROOT,env=env,capture_output=True,timeout=480)
            (out/(k+".log")).write_bytes(p.stdout+p.stderr);return k,p.returncode
        with ThreadPoolExecutor(3) as pool:codes=dict(pool.map(invoke,args.items()))
    checks=read(out/"raw/checks.json") if (out/"raw/checks.json").is_file() else []
    save(out/"execution.json",dict(registration=reg,candidate=ref(pkg) if not dev else None,started_at=start,ended_at=now(),exit_codes=codes,criteria=len(checks),passed=bool(checks) and all(r["passed"] for r in checks) and not any(codes.values()),
        raw=[ref(p) for p in sorted(out.rglob("*")) if p.is_file()]))
    assert read(out/"execution.json")["passed"],codes
if __name__=="__main__":run(*sys.argv[1:])

