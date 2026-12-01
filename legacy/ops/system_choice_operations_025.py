"""Bind current receiver outputs to the original numeric, catalog, metadata and trace predicates."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_regression_025 as trial

TASKS = {"T01":"numeric","T-AC-01":"numeric","T-AC-09":"numeric","T-AC-03":"catalog",
         "T-AC-04":"catalog","T-AC-02":"metadata","T-AC-17":"trace"}
DEST = trial.OUT.parent/"business"


def freeze(path,value):
    if path.exists():
        assert json.loads(path.read_bytes()) == value
    else:
        with path.open("xb") as out: out.write(trial.encode(value))


def selected(task):
    jobs = []
    for file in sorted(trial.OUT.glob("worker-*.sqlite")):
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as db:
            for arm,seed,blob,digest in db.execute("SELECT variant,seed,raw,sha256 FROM cells WHERE task=?",(task,)):
                assert sha256(blob).hexdigest() == digest
                raw = json.loads(blob)
                model = raw["delivery"]
                assert model and model["body_sha256"]==raw["receipt"]["sha256"] and not model["response"]["truncated"]
                chosen = raw["options"]["ABC".index(model["response"]["content"].strip())]
                jobs.append(dict(task=task,variant=arm,seed=seed,model_pin=digest,selected=chosen,
                    source=dict(path=file.relative_to(trial.ROOT).as_posix(),row_sha256=digest)))
    return sorted(jobs,key=lambda j:(j["variant"],j["seed"]))


def run(task):
    group = TASKS[task]
    out = DEST/task
    out.mkdir(parents=True,exist_ok=True)
    if (out/"result.json").exists(): return
    jobs = selected(task)
    if len(jobs)!=42:
        raise ValueError(f"{task}: committed {len(jobs)}/42")
    assert len(set((j["variant"],j["seed"]) for j in jobs)) == 42
    base = trial.BASE/"evaluation"
    prior = base/("numeric-advice-024/recovery-003/protocol.json" if group=="numeric"
                  else f"keyed-reads-024/{group}/run-001/protocol.json")
    old = json.loads(prior.read_bytes())
    executor = trial.ROOT/"ops"/("system_evaluation_business_recovery_024.py" if group=="numeric" else "system_keyed_reference_reads.py")
    if group!="numeric":
        jobs=[dict(task=j["task"],variant=j["variant"],seed=j["seed"],model_sha256=j["model_pin"],
                   worker=j["source"],option=j["selected"]) for j in jobs]
    freeze(out/"jobs.json",jobs)
    reg=out/"protocol.json"
    freeze(reg,dict(candidate=trial.pin(trial.ZIP),fixed=trial.pin(trial.OUT/"protocol.json"),prior=trial.pin(prior),
        executor=trial.pin(executor),driver=trial.pin(Path(__file__).resolve()),jobs=trial.pin(out/"jobs.json"),
        registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else trial.stamp(),
        **({"rule":old["rule"]} if group=="numeric" else {"expected":{task:old["expected"][task]}})))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=trial.ZIP
    began=trial.stamp()
    with TemporaryDirectory(prefix="eaief025ops-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve(); home=work/"app";home.mkdir()
        candidate_env.stage(home,"trial")
        if group=="numeric":
            import system_evaluation_business_recovery_024 as executor_module
            def invoke(argv,**kwargs):
                return subprocess.run(argv,**dict(kwargs,cwd=trial.TMP.resolve()))
            executor_module.subprocess=SimpleNamespace(run=invoke)
            result=executor_module.numeric(home,out,work)
        else:
            if group=="metadata":
                for name in ("scoped_fixture","ingestion"):
                    file=Path("tests/sources")/(name+".py")
                    if not (home/file).exists(): shutil.copyfile(trial.ROOT/file,home/file)
            proc=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",executor,"worker",home,out,group],
                                cwd=trial.TMP.resolve(),capture_output=True)
            (out/("native-"+began.replace(":","-")+".log")).write_bytes(proc.stdout+proc.stderr)
            proc.check_returncode()
            raw=out/"observations.json"
            records=json.loads(raw.read_bytes())
            rows=[dict(task=r["task"],variant=r["variant"],seed=r["seed"],model_pin=r["model_sha256"],
                       control=r["control_pass"],joint=r["matches_business_answer"],
                       raw=dict(file=trial.pin(raw),key=[r["task"],r["variant"],r["seed"]])) for r in records]
            result=dict(rows=rows,controls=sum(r["control"] for r in rows),joint=sum(r["joint"] for r in rows))
    assert len(result["rows"])==42
    freeze(out/"result.json",dict(candidate=trial.pin(trial.ZIP),protocol=trial.pin(reg),started=began,
                                  finished=trial.stamp(),task=task,**result))


if __name__=="__main__":
    for value in sys.argv[1:]: run(value)
