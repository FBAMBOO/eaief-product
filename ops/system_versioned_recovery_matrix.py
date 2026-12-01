"""Execute the original 240 paired physical worker-exit trials and both installed-product workflow arms under current W03 scope."""
from datetime import datetime,timedelta,timezone
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,now,save
from system_trace_release import paths,SERVICE
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

SELF=Path(__file__).resolve()
RUNNER="tests/workflow/recovery_engines.py";ENGINE="experiments/W03/engines.py";SHORT="tests/workflow/short_worker.py"
MEMBERS="evidence/baselines/members.tsv"


def run(ver,attempt):
    base,pkg=paths(ver);candidate=ref(pkg)
    ledger_ref=read(BASE/"dispatch/current.json")["ledger"];ledger=read(ROOT/ledger_ref["path"])
    scopes=ledger["nodes"]["S-SCOPE-W03-T03"]
    assert ledger["reference_candidate"]==candidate and scopes["state"]=="AUTO_ADMITTED" and not ledger["nodes"]["W03-T03"]["waiting_on"]
    dag=read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]
    parents={n["id"]:n["deps"] for n in dag if n["id"] in ("W03-T03","CHECK-P07","W13-T03")}
    out=base/"w03-recovery-matrix"/attempt;out.mkdir(parents=True)
    original=read(ROOT/"evidence/W03-T03/attempt-001/frozen-pairs/manifest.json")
    inputs=ROOT/".runtime/verified";assert all(ref(inputs/n)["sha256"]==s for n,s in original["inputs"].items())
    engine_home=Path(gettempdir()).resolve()/"eaief_f2_service_replay_805036be"
    engine_sha=hashlib.sha256((engine_home/"bins/temporal.exe").read_bytes()).hexdigest()
    assert engine_sha==original["temporal_sha256"]
    plan=out/"registration.json";start=datetime.now(timezone.utc)
    save(plan,dict(revision="CR-F2-005",candidate=candidate,registered_at=start.isoformat(),until=(start+timedelta(hours=2)).isoformat(),
        ledger=ledger_ref,scope=scopes["receipt"],dependencies=parents,runner=ref(SELF),instruments={n:ref(ROOT/n) for n in (RUNNER,ENGINE,SHORT,MEMBERS)},
        original_source=ref(ROOT/"evidence/W03-T03/attempt-001/frozen-pairs/manifest.json"),frozen_input_hashes=original["inputs"],temporal_binary=engine_sha,
        expected="Eight ordered transaction boundaries x 30 separate repeats x direct DB and Temporal using the same frozen E1 worker. Each of 480 first processes must physically exit before a fresh resume. Separate historical long-wait and whole Temporal service restart. Two current candidate product paths compare task budget, native PostgreSQL state and signed source receipt without stale or duplicate effects. Keep the populations separate."))
    begin=now()
    with TemporaryDirectory(prefix="w03-recovery-matrix-",ignore_cleanup_errors=True) as name:
        home=Path(name).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        for n in (RUNNER,ENGINE,SHORT,MEMBERS):
            f=home/n;f.parent.mkdir(parents=True,exist_ok=True);body=(ROOT/n).read_bytes()
            if f.exists():assert f.read_bytes()==body
            if n in (ENGINE,RUNNER,SHORT):
                body=body.replace(b'producer_id="Codex /root/core"',b'producer_id="EAIEF automated W03 recovery replay"').replace(
                    b'producer_id="Codex /root/baselines"',b'producer_id="EAIEF automated W03 recovery replay"')
            if n==RUNNER:
                old=b'approved_scope_subject="295ebdf192e3c7de5c7e3d3f3e98593a93694b45466bd2dd1a17bf426889f43e"'
                assert body.count(old)==1
                body=body.replace(old,b"approved_scope_subject="+repr(scopes["receipt"]).encode("ascii"))
            f.write_bytes(body)
        temp=Path(gettempdir()).resolve();pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
        env={**os.environ,"TEMP":str(temp),"TMP":str(temp),"PATH":str(pg)+os.pathsep+os.environ["PATH"]}
        with (out/"run.log").open("xb") as log:
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",home/RUNNER,home/".runtime/verified",engine_home,pg,out/"raw"],cwd=home,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=6000)
    save(out/"execution.json",dict(candidate=candidate,registration=ref(plan),started_at=begin,ended_at=now(),exit=p.returncode,
         raw=[ref(f) for f in sorted((out/"raw").rglob("*")) if f.is_file()],log=ref(out/"run.log")))
    assert p.returncode==0,p.returncode


if __name__=="__main__":run(*sys.argv[1:])

