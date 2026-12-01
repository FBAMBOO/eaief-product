"""Replay the original knowledge lifecycle on the active reference package, once per fresh native store."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

SELF=Path(__file__).resolve()
NODE="W12-T10"
DRIVER=ROOT/"tests/system/cases/CASE-06/run.py"
BLIND=ROOT/"evidence/W12-T10/independent-core-holdout-001"


def run(ver,attempt):
    base,package=paths(ver)
    current=read(BASE/"dispatch/current.json")["ledger"]
    ledger=read(ROOT/current["path"]);subject=ref(package)
    assert ledger["reference_candidate"]==subject
    scope=ledger["nodes"]["S-SCOPE-"+NODE];assert scope["state"]=="AUTO_ADMITTED" and not ledger["nodes"][NODE]["waiting_on"]
    out=base/"knowledge-case"/attempt;out.mkdir(parents=True)
    start=datetime.now(timezone.utc)
    plan=out/"registration.json"
    save(plan,dict(revision="CR-F2-005",candidate=subject,registered_at=start.isoformat(),until=(start+timedelta(minutes=30)).isoformat(),
        ledger=current,nodes=[NODE],scopes={NODE:scope["receipt"]},runner=ref(SELF),driver=ref(DRIVER),guard=ref(ROOT/"ops/system_test_permit.py"),
        commitment=ref(BLIND/"commitment.json"),dataset=ref(BLIND/"inputs.json"),previously_revealed_answers=ref(BLIND/"revealed-expected.json"),
        attribution="Only the static producer identity in the historical observer is replaced by the actual automated runner; data and predicates are unchanged.",
        expected="Two fresh native stores, all 21 original steps, matching per-case outputs, verified typed references and source signatures, revoked knowledge excluded after restoration. The previously revealed reference is a regression oracle."))
    oracle=read(BLIND/"commitment.json")
    assert oracle["input_sha256"]==ref(BLIND/"inputs.json")["sha256"] and oracle["salted_expected_sha256"]==ref(BLIND/"revealed-expected.json")["sha256"]
    candidate_env.CANDIDATE=package
    begin=now()
    def fresh(index):
        group=out/index;group.mkdir();opened=now();temp=Path(gettempdir()).resolve()
        with TemporaryDirectory(prefix="knowledge-case-",ignore_cleanup_errors=True) as directory:
            home=Path(directory).resolve();candidate_env.stage(home,"trial")
            driver=home/DRIVER.relative_to(ROOT);driver.parent.mkdir(parents=True,exist_ok=True)
            body=DRIVER.read_bytes();prior=b'producer_id="Codex /root/baselines"';actual=b'producer_id="EAIEF automated knowledge regression"'
            assert body.count(prior)==1;driver.write_bytes(body.replace(prior,actual))
            guard=home/"tests/system/permit_guard.py";guard.parent.mkdir(parents=True,exist_ok=True);guard.write_bytes((ROOT/"ops/system_test_permit.py").read_bytes())
            args=[SERVICE,"-I","-B","-X","utf8",driver,home/".runtime/verified",temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",BLIND/"inputs.json",group/"raw"]
            env={**os.environ,"TEMP":str(temp),"TMP":str(temp),"EAIEF_TEST_REGISTRATION":str(plan),"EAIEF_TEST_REPOSITORY":str(ROOT)}
            result=subprocess.run(args,cwd=home,env=env,capture_output=True,timeout=700)
            (group/"run.log").write_bytes(result.stdout+result.stderr)
        save(group/"end.json",dict(registration=ref(plan),candidate=subject,started_at=opened,ended_at=now(),exit=result.returncode,
            raw=[ref(p) for p in sorted(group.rglob("*")) if p.is_file()]))
        return result.returncode
    with ThreadPoolExecutor(2) as pool:results=dict(zip(("first","fresh"),pool.map(fresh,("first","fresh"))))
    save(out/"execution.json",dict(registration=ref(plan),candidate=subject,started_at=begin,ended_at=now(),codes=results,
        groups={k:ref(out/k/"end.json") for k in results}))
    assert not any(results.values()),results


if __name__=="__main__":run(*sys.argv[1:])

