"""Execute admitted CASE-02 and AC-07 independently scoped on the sealed 016-r2 candidate."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import ref,encoded,atomic

CANDIDATE=ROOT/"evidence/system-revision/005/release-016/r2/candidate/EAIEF-REF.zip"
OUT=ROOT/"evidence/system-revision/005/evaluation"
SERVICE=Path(gettempdir())/"e3q11a/service/python.exe"
CARDS=ROOT/".runtime/verified/plan/tasks/session_cards.json"
FIXTURES=["tests/system/acceptance/synthetic/gate_context.py","tests/system/acceptance/synthetic/discovery_race.py",
          "evidence/W06-T03/independent-core-blind-001/released-inputs.json"]

def now():return datetime.now(timezone.utc).isoformat()

def run(task):
    assert ref(CANDIDATE)["sha256"]=="c8b3dfc20e9d5e0b7b252953f2cda972bf3769c21c9af3bd6c1f78df576e63a9"
    case=task=="W12-T06"; candidate_env.CANDIDATE=CANDIDATE
    card=next(c for c in json.loads(CARDS.read_bytes())["tasks"] if c["id"]==task)
    folder=OUT/(task+"-016-r2")
    folder.mkdir(exist_ok=True); protocol=folder/"protocol.json"
    plan=dict(registered_at=json.loads(protocol.read_bytes())["registered_at"] if protocol.exists() else now(),revision="CR-F2-005",
        task=task,candidate=ref(CANDIDATE),standard=ref(CARDS),oracle=card["case_spec"] if case else card["system_cases"],
        environment="isolated reference candidate, local loopback and synthetic sources",driver=ref(Path(__file__).resolve()),
        harness=[] if case else [ref(ROOT/k) for k in FIXTURES],
        criteria=card["acceptance"],method=card["test_method"],preregistered_scopes=["CASE-02"] if case else ["T-AC07-P","T-AC07-N","T-AC07-R"])
    if protocol.exists() and json.loads(protocol.read_bytes())!=plan:raise ValueError("Different registered scope")
    if not protocol.exists():atomic(protocol,encoded(plan))
    with TemporaryDirectory(prefix="e3-card-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve()
        candidate_env.stage(home,"trial")
        for name in ([] if case else FIXTURES):
            file=home/name
            if not file.exists():
                file.parent.mkdir(parents=True,exist_ok=True);os.link(ROOT/name,file)
            assert sha256(file.read_bytes()).digest()==sha256((ROOT/name).read_bytes()).digest()
        entries=[]
        for target in plan["preregistered_scopes"]:
            if (folder/(target+"-run.json")).exists():
                entries.append(json.loads((folder/(target+"-run.json")).read_bytes()));continue
            seq=1
            while (folder/(target+"-"+str(seq))).exists():seq+=1
            output=folder/(target+"-"+str(seq))
            worker=home/("integrations/20261130/analysis-cases/run.py" if case else FIXTURES[0])
            args=[SERVICE,"-I","-B","-X","utf8",worker]
            if case:args.append(target)
            started=now()
            proc=subprocess.run(args+[output],cwd=home,capture_output=True)
            evidence=dict(target=target,started=started,finished=now(),exit_code=proc.returncode,
                       stdout=proc.stdout.decode("utf8","replace"),stderr=proc.stderr.decode("utf8","replace"),
                       files=[ref(f) for f in sorted(output.glob("*")) if f.is_file()],protocol=ref(protocol))
            atomic(folder/(target+"-"+str(seq)+".json"),encoded(evidence))
            if proc.returncode:raise RuntimeError(evidence["stderr"][-2000:])
            if case:
                raw=json.loads((output/"observations.json").read_bytes())
                assert [r["step"] for r in raw]==[r["run_id"] for r in card["case_spec"]["steps"]]
                evidence.update(measurements=len(raw),raw=ref(output/"observations.json"),negative=card["case_spec"]["negative_branches"])
            else:
                raw=json.loads((output/"checks.json").read_bytes())
                checks=[r for r in raw if r["case"]==target]
                assert checks and all(r["actual"]==r["expected"] for r in checks)
                evidence.update(measurements=len(checks),checks=checks,raw=ref(output/"native.json"))
            atomic(folder/(target+"-run.json"),encoded(evidence));entries.append(evidence)
    atomic(folder/"result.json",encoded(dict(protocol=ref(protocol),entries=entries,scopes=len(entries),independent_review="pending")))
if __name__=="__main__":run(sys.argv[1])
