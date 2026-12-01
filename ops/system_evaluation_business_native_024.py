"""Run the original engineering, resource and numeric work against the sealed 024 model keys."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_post_018 as earlier
import system_matrix_retest_024 as current
import system_engineering_cells as engineering
from system_evaluation_policy_blind import once
f=current.f
BASE=current.ROOT
HERE=Path(__file__).resolve()
LABEL={"resource":"resource-workflow","numeric":"numeric-advice","engineering":"engineering-workflow"}


def area(group):return BASE/(LABEL[group]+"-024")


def bind():
    earlier.CAND=current.PKG;earlier.source=current;earlier.area=area
    earlier.setup_resource()


def register(group):
    out=area(group);out.mkdir(exist_ok=True);prev=BASE/(LABEL[group]+"-018")/"protocol.json";rule=f.read(prev)
    mat=current.folder("fixed");sources=f.ref(mat/"result.json")
    if group=="engineering":
        engineering.PANEL=mat;engineering.PACKAGE=current.PKG
        jobs=engineering.inputs();assert len(jobs)==84
        f.atomic(out/"model-inputs.json",f.encoded(jobs));inputs=f.ref(out/"model-inputs.json")
    elif group=="numeric":
        jobs=earlier.decisions(group);assert len(jobs)==126
        f.atomic(out/"jobs.json",f.encoded(jobs));inputs=f.ref(out/"jobs.json")
    else:inputs=sources
    p=out/"protocol.json"
    reg=dict(registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),candidate=f.ref(current.PKG),rule=rule.get("rule",{}),
      inputs=inputs,original_protocol=f.ref(prev),model=sources,driver=f.ref(HERE),previous_implementation=f.ref(Path(earlier.__file__).resolve()),
      executor=f.ref(Path({"engineering":engineering.__file__,"resource":earlier.workflows.resource.__file__,"numeric":earlier.numeric.__file__}[group]).resolve()),
      criterion="Exercise the identical previously registered operations and oracle for every current model key including incorrect proposals. Retain actual native output, effects and initial state. No cross-version assignment.")
    if p.exists():assert f.read(p)==reg
    else:once(p,reg)
    if group=="resource":earlier.workflows.bind(group)


def parent(group):
    bind();register(group);out=area(group)
    if (out/"result.json").exists():return
    with TemporaryDirectory(prefix="eaief-keyed024-",ignore_cleanup_errors=True) as tmp:
        root=Path(tmp).resolve();home=root/"app";home.mkdir()
        f.candidate_env.CANDIDATE=current.PKG;f.candidate_env.stage(home,"T04" if group=="resource" else "trial")
        if group=="engineering":cmd=[engineering.SERVICE,"-I","-B","-X","utf8",engineering.__file__,"child",home,out,root,sys.executable]
        else:cmd=[f.SERVICE,"-I","-B","-X","utf8",HERE,"perform",group,home]
        start=f.now();p=subprocess.run(cmd,cwd=f.ROOT,capture_output=True)
        log=dict(start=start,end=f.now(),code=p.returncode)
        f.atomic(out/("worker-"+start.replace(":","-")+".log"),p.stdout+p.stderr)
        if p.returncode:
            once(out/("failure-"+start.replace(":","-")+".json"),log);raise RuntimeError(p.stderr.decode("utf8","replace")[-900:])
        once(out/"execution.json",log)
    if group=="resource":result=earlier.workflows.verify_resource(out)
    elif group=="engineering":
        rows=[]
        for line in (out/"cells.jsonl").read_bytes().splitlines():
            row=json.loads(line);ops=[v["request"]["verb"] for v in row["effects"]]
            rows.append(dict(task=row["task"],variant=row["variant"],seed=row["seed"],model_pin=row["raw_sha256"],route=row["route"],
                             effects=ops,joint=ops==["deploy","rollback"] and row["route"]=="reviewed"))
        assert len(rows)==len({(r["task"],r["variant"],r["seed"]) for r in rows})==84
        result=dict(rows=rows,archive=f.ref(out/"native.zip"),builds=f.ref(out/"builds.json"),raw=f.ref(out/"cells.jsonl"))
    else:
        rows=[]
        for v in f.read(out/"jobs.json"):
            p=out/(v["model_pin"]+".json");r=f.read(p);rows.append({k:r[k] for k in ("task","variant","seed","model_pin","control","joint")}|dict(raw=f.ref(p)))
        assert len(rows)==126
        result=dict(rows=rows,controls=sum(r["control"] for r in rows),joint=sum(r["joint"] for r in rows))
    once(out/"result.json",dict(candidate=f.ref(current.PKG),protocol=f.ref(out/"protocol.json"),execution=f.ref(out/"execution.json"),**result))


if __name__=="__main__":
    if sys.argv[1]=="perform":
        bind();earlier.worker(sys.argv[2],Path(sys.argv[3]))
    else:parent(sys.argv[1])
