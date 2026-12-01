"""Independently read the disclosed F4 control receipts and original model observation bytes."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
F4=ROOT/"evidence/revised-generic/20261130/f4"


def pin(raw):
    return sha256(raw).hexdigest()


def verify(groups,out):
    design=json.loads((F4/"trial-design.json").read_bytes())
    specs={(r["task"],r["arm"],r["seed"]):r for r in design["keys"]}
    assert len(specs)==len(design["keys"])==16*42
    evidence=ROOT/"evidence/isolated-development/20261130/matrix-concise/observations.sqlite"
    checked=[]
    results={}
    with closing(sqlite3.connect(evidence.as_uri()+"?mode=ro&immutable=1",uri=True)) as model:
        for g in groups:
            jobs=[]
            by_task=Counter()
            for archive in sorted((F4/"runs"/g).glob("*.zip")):
                with ZipFile(archive) as z:
                    receipt=json.loads(z.read("receipt.json"))
                    arm,seed=receipt["arm"],receipt["seed"]
                    assert archive.stem==f"{arm}-{seed}" and z.testzip() is None
                    assert design["registered_at"]<=receipt["started"]<=receipt["finished"]
                    assert receipt["status"]=="passed" and pin((ROOT/receipt["script"]).read_bytes())==receipt["script_sha256"]
                    assert {k:pin(z.read(k)) for k in z.namelist() if k!="receipt.json"}==receipt["raw"]
                    checks=json.loads(z.read("checks.json"))
                    assert all(r["passed"] and r.get("actual",r.get("observed"))==r["expected"] for r in checks)
                    for task,count in receipt["checks"].items():
                        actual=len(checks) if g in {"handoff","score"} else sum(r["case"].startswith(task.replace("T-AC-","T-AC")+"-") for r in checks)
                        assert actual==count>0
                        planned=specs[task,arm,seed]
                        request,response=model.execute("SELECT request,response FROM cells WHERE task=? AND variant=? AND seed=?",
                                                       (task,arm,seed)).fetchone()
                        assert (pin(request),pin(response))==(planned["request_sha256"],planned["response_sha256"])
                        assert json.loads(request)["seed"]==seed
                        by_task[task]+=1
                    jobs.append(dict(archive=archive.name,sha256=pin(archive.read_bytes()),assertions=len(checks)))
            assert len(jobs)==42 and all(v==42 for v in by_task.values())
            checked+=jobs
            results[g]=dict(controls=jobs,task_keys=by_task)
    out.mkdir(parents=True,exist_ok=False)
    doc=dict(reviewer="Codex /root/reftrial",at=datetime.now(timezone.utc).isoformat(),candidate=design["candidate"],
             design_sha256=pin((F4/"trial-design.json").read_bytes()),producer="Codex /root/fullf4",groups=results,
             native_jobs=len(checked),assertions=sum(i["assertions"] for i in checked),
             status="ACCEPTED_DISCLOSED_NATIVE_CONTROL_RECEIPTS",limits="The original advisory inference varies by arm. "
             "Repeated deterministic controls are not independently varied model treatments, blind domain evaluations or cost approval.")
    (out/"review.json").write_text(json.dumps(doc,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    verify(sys.argv[2:],Path(sys.argv[1]).resolve())
