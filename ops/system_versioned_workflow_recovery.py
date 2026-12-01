"""Observe current native direct and Temporal task recovery, keeping historical paired experiments as separate evidence."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
from zipfile import ZipFile
import json

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,now,save
from system_trace_release import paths,SERVICE
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

SELF=Path(__file__).resolve()
TEST=ROOT/"tests/workflow"
PRIOR=BASE/"operations/015/workflow-readback.json"
CASES={"budget":"budget_ledger.py","paired":"recovery_engines.py"}

def run(ver,attempt):
    base,pkg=paths(ver);subject=ref(pkg);pin=read(BASE/"dispatch/current.json")["ledger"];book=read(ROOT/pin["path"])
    assert book["reference_candidate"]==subject and book["nodes"]["S-SCOPE-W13-T03"]["state"]=="AUTO_ADMITTED"
    folder=base/"workflow-recovery"/attempt;folder.mkdir(parents=True);register=folder/"registration.json"
    old=read(PRIOR);temp=Path(gettempdir()).resolve()
    with ZipFile(pkg) as zp:actual=json.loads(zp.read("inventory.json"))
    closure={name:dict(previous=value,current=actual[name]) for name,value in old["component_match"].items()}
    save(register,dict(revision="CR-F2-005",candidate=subject,scope=book["nodes"]["S-SCOPE-W13-T03"]["receipt"],ledger=pin,registered_at=now(),runner=ref(SELF),
        dataset={key:ref(TEST/f) for key,f in CASES.items()},original_reconciler=ref(TEST/"independent_engines.py"),old_evidence=ref(PRIOR),component_hashes=closure,
        expected="Direct and Temporal separate workers must both match fixed expected outcomes, one durable receiver effect per workload, zero stale effects, a verified terminal state, nonnegative budget, and completion within 300 seconds; 54 normal budget checks. Previously measured 240 disturbance pairs are historical."))
    candidate_env.CANDIDATE=pkg;start=now()
    def one(key):
        group=folder/key;group.mkdir();begin=now()
        with TemporaryDirectory(prefix="reference-workflow-",ignore_cleanup_errors=True) as scratch:
            home=Path(scratch).resolve();candidate_env.stage(home,"trial")
            here=home/"tests/workflow";here.mkdir(exist_ok=True)
            for name in (CASES[key],"short_worker.py"):
                src=TEST/name;dest=here/name
                if dest.is_file():assert dest.read_bytes()==src.read_bytes()
                # Source metadata is fixed in the historical observation scripts. Attribute this observation to the executable runner.
                body=src.read_bytes().replace(b'producer_id="Codex /root/core"',b'producer_id="EAIEF automated workflow regression"')
                dest.write_bytes(body)
            inputs=home/".runtime/verified";pg=temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
            if key=="paired":
                code="import asyncio,runpy,sys;from pathlib import Path; p=list(map(Path,sys.argv[1:])); asyncio.run(runpy.run_path(str(p[0]))['compare'](*p[1:]))"
                args=["-c",code,here/CASES[key],inputs,temp/"eaief_f2_service_replay_805036be",pg,group/"raw"]
            else:args=[here/CASES[key],inputs,group/"raw"]
            env={**os.environ,"TEMP":str(temp),"TMP":str(temp),"PATH":str(pg)+os.pathsep+os.environ["PATH"]}
            proc=subprocess.run([SERVICE,"-I","-B","-X","utf8",*args],env=env,cwd=home,capture_output=True,timeout=600)
            (group/"run.log").write_bytes(proc.stdout+proc.stderr)
        save(group/"end.json",dict(candidate=subject,registration=ref(register),started_at=begin,ended_at=now(),exit=proc.returncode,
                raw=[ref(f) for f in sorted(group.rglob("*")) if f.is_file()]))
        return proc.returncode
    with ThreadPoolExecutor(2) as threads:codes=dict(zip(CASES,threads.map(one,CASES)))
    save(folder/"execution.json",dict(candidate=subject,registration=ref(register),started_at=start,ended_at=now(),codes=codes,
        groups={k:ref(folder/k/"end.json") for k in codes}))
    assert not any(codes.values()),codes


if __name__=="__main__":run(*sys.argv[1:])

