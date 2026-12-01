"""Rebuild and execute the engineering routes under the actual 018 plan and stage authority."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_post_018 import f,CAND,BASE,source
import system_engineering_cells as original
OUT=BASE/"engineering-workflow-018"
def run():
    OUT.mkdir(exist_ok=True);p=OUT/"protocol.json";matrix=source.folder("fixed")
    original.PANEL=matrix;original.PACKAGE=CAND
    jobs=original.inputs();assert len(jobs)==84;f.atomic(OUT/"model-inputs.json",f.encoded(jobs))
    reg=dict(registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),candidate=f.ref(CAND),execution_candidate=f.ref(CAND),
        model_inputs=f.ref(OUT/"model-inputs.json"),model_protocol=f.ref(matrix/"protocol.json"),model_result=f.ref(matrix/"result.json"),
        routes=original.ROUTES,driver=f.ref(Path(__file__).resolve()),actual_executor=f.ref(Path(original.__file__).resolve()),
        prior=f.ref(BASE.parent/"engineering/same-016/run-001/protocol.json"),criterion="Rebuild native valid/invalid physical CI and replay submitted decisions on current release 018, including paired changes and daily committed responses.")
    if p.exists():assert f.read(p)==reg
    else:f.atomic(p,f.encoded(reg))
    if (OUT/"result.json").is_file():return
    with TemporaryDirectory(prefix="engi18-") as scratch:
        temp=Path(scratch).resolve();home=temp/"app";home.mkdir();f.candidate_env.CANDIDATE=CAND;f.candidate_env.stage(home,"trial")
        start=f.now();proc=subprocess.run([original.SERVICE,"-I","-B","-X","utf8",original.__file__,"child",home,OUT,temp,sys.executable],cwd=f.ROOT,capture_output=True,timeout=1600)
    f.atomic(OUT/"worker.log",proc.stdout+proc.stderr);f.atomic(OUT/"execution.json",f.encoded(dict(start=start,finish=f.now(),code=proc.returncode)))
    if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-950:])
    rows=[]
    for line in (OUT/"cells.jsonl").read_bytes().splitlines():
        import json
        r=json.loads(line);ops=[o["request"]["verb"] for o in r["effects"]]
        rows.append(dict(task=r["task"],variant=r["variant"],seed=r["seed"],model_pin=r["raw_sha256"],route=r["route"],effects=ops,joint=len(ops)==2 and ops==["deploy","rollback"] and r["route"]=="reviewed"))
    assert len(rows)==len({(r["task"],r["variant"],r["seed"]) for r in rows})==84
    f.atomic(OUT/"result.json",f.encoded(dict(protocol=f.ref(p),execution=f.ref(OUT/"execution.json"),rows=rows,
        raw=f.ref(OUT/"cells.jsonl"),archive=f.ref(OUT/"native.zip"),builds=f.ref(OUT/"builds.json"))))
if __name__=="__main__":run()
