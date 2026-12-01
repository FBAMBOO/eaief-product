"""Rerun the signed end-to-end CASE03 with the previously frozen current diagnostic wording."""
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
SELF=Path(__file__).resolve()
def run(ver):
    dest,pkg=paths(ver);failed=dest/"engineering-and-actions/run-001/CASE-03/end.json"
    assert read(failed)["exit"]!=0
    prior=read(BASE/"engineering/ac10/run-001/protocol.json");adapter=ROOT/prior["adapted_harness"]["path"]
    source="tests/system/cases/CASE-03/run_case.py";oracle="tests/system/cases/CASE-03/oracle.json"
    original=(ROOT/source).read_text("utf8");assert original.count("grain_mismatch")==1 and original.replace("grain_mismatch","Missing matched employee-day values")==adapter.read_text("utf8")
    assert ref(adapter)==prior["adapted_harness"] and ref(ROOT/oracle)==prior["oracle"]
    last=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/last["path"]);node="W12-T07";scope=book["nodes"]["S-SCOPE-"+node]
    assert book["reference_candidate"]==ref(pkg) and not book["nodes"][node]["waiting_on"] and scope["state"]=="AUTO_ADMITTED"
    out=dest/"engineering-and-actions/case03-002";out.mkdir(parents=True)
    start=datetime.now(timezone.utc);guard=ROOT/"ops/system_test_permit.py"
    save(out/"registration.json",dict(revision="CR-F2-005",candidate=ref(pkg),ledger=last,nodes=[node],scopes={node:scope["receipt"]},registered_at=start.isoformat(),until=(start+timedelta(minutes=35)).isoformat(),
        prior_failure=ref(failed),entry=ref(ROOT/source),adapter=ref(adapter),oracle=ref(ROOT/oracle),runner=ref(SELF),permit_guard=ref(guard),
        expected="Exactly the original 21-step scenario. Retain the specific rejection of a missing employee-day grain on the native worker; the only source-level difference from the signed fixture is the exact compatibility text preregistered before this release, previously used for AC10."))
    begin=now();sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="case03-native-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        for target,asset in ((source,adapter),(oracle,ROOT/oracle),("tests/system/permit_guard.py",guard)):
            p=home/target;p.parent.mkdir(parents=True,exist_ok=True)
            if p.exists():assert p.read_bytes()==asset.read_bytes()
            else:shutil.copyfile(asset,p)
        tt=Path(gettempdir()).resolve();args=[home/source,home/".runtime/verified",tt/"eaief-dev-51fad9a6/core-pg/pgsql/bin",tt/"e3q11c/dbt/python.exe",sys.executable,tt/"eaief_e2_reportviewer_packages",tt/"eaief-e3-rdl-schema-1125",out/"raw"]
        q=subprocess.run([SERVICE,"-I","-B","-X","utf8",*args],cwd=ROOT,env={**os.environ,"TMP":str(tt),"TEMP":str(tt),"EAIEF_TEST_REGISTRATION":str(out/"registration.json"),"EAIEF_TEST_REPOSITORY":str(ROOT)},capture_output=True,timeout=1500)
        (out/"run.log").write_bytes(q.stdout+q.stderr)
    save(out/"execution.json",dict(candidate=ref(pkg),registration=ref(out/"registration.json"),started_at=begin,ended_at=now(),exit=q.returncode,raw=[ref(f) for f in sorted(out.rglob("*")) if f.is_file()]))
    assert not q.returncode
if __name__=="__main__":run(sys.argv[1])

