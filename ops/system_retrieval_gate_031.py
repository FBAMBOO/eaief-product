"""Run the frozen full-versus-baseline comparison on the source presentation candidate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_overall_gate_030 as reference
from system_choice_operations_025 import freeze,trial

ORIGINAL = reference.AREA
AREA = trial.BASE/"remediation-031/gate"
ZIP = trial.BASE/"release-031/candidate/EAIEF-REF.zip"
SELF = Path(__file__).resolve()


def register():
    AREA.mkdir(parents=True,exist_ok=True)
    protocol = AREA/"registration.json"
    previous = ORIGINAL/"registration.json"
    baseline = reference.read(previous)
    impact = reference.read(ZIP.parent.parent/"impact.json")
    assert baseline["candidate"]==impact["parent"] and trial.pin(ZIP)==impact["candidate"]
    for key in ("driver","native_driver","public_metadata","source_builder"):
        src=baseline[key]
        assert trial.pin(trial.ROOT/src["path"])==src
    public = reference.read(trial.ROOT/baseline["public_metadata"]["path"])
    freeze(AREA/"public-task-metadata.json",public)
    assert len(public)==24 and baseline["denominator"]==288
    for mode in reference.MODES:
        (AREA/mode).mkdir(exist_ok=True)
    freeze(protocol,dict(baseline,registered_at=reference.read(protocol)["registered_at"] if protocol.exists() else trial.stamp(),
        parent_protocol=trial.pin(previous),previous_gate=trial.pin(ORIGINAL/"end.json"),candidate=trial.pin(ZIP),
        driver=trial.pin(SELF),source_execution=trial.pin(Path(reference.__file__).resolve()),
        public_metadata=trial.pin(AREA/"public-task-metadata.json"),
        method="Execute the original 24-task, two-arm, three-seed fixed and free gate. Rebuild source materials from the frozen SQLite corpus and use native installed 031. Use the original declared noninferiority threshold, licensed weights and original ceilings. No per-task selection of a renderer or alternative output."))
    return protocol,public


def run():
    protocol,tasks=register()
    end=AREA/"end.json"
    if end.exists():
        sealed=reference.read(end)
        assert sealed["registration"]==trial.pin(protocol) and sealed["candidate"]==trial.pin(ZIP)
        for segment in sealed["regimes"].values():
            for item in segment["rows"]+segment["sources"]:
                assert item==trial.pin(trial.ROOT/item["path"])
        print(trial.pin(end))
        return
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    completed={}
    with TemporaryDirectory(prefix="ea-gate031-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve()
        candidate_env.CANDIDATE=ZIP
        candidate_env.stage(home,"trial")
        for mode in reference.MODES:
            folder=AREA/mode
            def execute(lane):
                with (folder/f"worker-{lane}.log").open("ab") as log:
                    subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",mode,home,str(lane)],
                                   cwd=home,stdout=log,stderr=log,check=True)
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(execute,range(3)))
            paths=sorted(folder.glob("worker-*.sqlite"))
            keys=[]
            for path in paths:
                with closing(sqlite3.connect(path.as_uri()+"?immutable=1&mode=ro",uri=True)) as db:
                    keys.extend(db.execute("SELECT task,variant,seed FROM cells"))
            assert len(paths)==3 and len(keys)==144
            assert set(keys)=={(t,a,s) for t in tasks for a in reference.ARMS for s in (42,43,44)}
            completed[mode]=dict(rows=[trial.pin(p) for p in paths],sources=[trial.pin(folder/f"source-{i}.json") for i in range(3)])
    freeze(end,dict(finished=trial.stamp(),registration=trial.pin(protocol),candidate=trial.pin(ZIP),regimes=completed))
    print(trial.pin(end))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        reference.AREA=AREA
        reference.ZIP=ZIP
        reference.worker(sys.argv[2],Path(sys.argv[3]),int(sys.argv[4]))
    else:
        run()
