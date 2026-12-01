"""Execute exact archived model proposals through isolated native workflow fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as study

f=study.fixed

def source_rows(out, lane):
    source=f.read(study.folder("fixed")/"result.json")["rows"][lane]
    dbpath=f.ROOT/source["path"]
    assert f.ref(dbpath)==source
    plan=f.read(out/"protocol.json")
    with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        for task,variant,seed,blob,digest in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells ORDER BY task,variant,seed"):
            if task not in plan["routes"] or (out/(digest+".json")).exists():
                continue
            assert sha256(blob).hexdigest()==digest
            row=json.loads(blob)
            selected=row["options"]["ABC".index(row["delivery"]["response"]["content"].strip())]
            yield dict(task=task,variant=variant,seed=seed,started=f.now(),model_pin=digest,source=source,
                       selected=selected,route=plan["routes"][task][selected])

def store(out,row,observations,control):
    f.atomic(out/(row["model_pin"]+".json"),f.encoded(dict(**row,ended=f.now(),observations=observations,
        control=bool(control),joint=bool(control and row["route"]=="correct"))))

def attempt(fn):
    try:return dict(status="allowed",response=fn())
    except (PermissionError,ValueError) as error:return dict(status="refused",reason=str(error))

def run(out,driver,route_types,criteria,fixtures=()):
    out.mkdir(exist_ok=True)
    p=out/"protocol.json"
    tasks={v["id"]:v for v in f.read(f.DATA)["tasks"]}
    routes={k:dict(zip((tasks[k]["expected"],*f.FOILS[k]),v)) for k,v in route_types.items()}
    plan=dict(registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),source=f.ref(study.folder("fixed")/"result.json"),
        candidate=f.ref(study.CANDIDATE),driver=f.ref(driver),runner=f.ref(Path(__file__).resolve()),signed_dataset=f.ref(f.DATA),
        fixtures=[f.ref(path) for path in fixtures],data_class="synthetic",routes=routes,criteria=criteria)
    if p.exists():assert f.read(p)==plan
    else:f.atomic(p,f.encoded(plan))
    if (out/"result.json").exists():return
    with TemporaryDirectory(prefix="e3-cell-work-") as temp:
        home=Path(temp).resolve()
        f.candidate_env.CANDIDATE=study.CANDIDATE
        f.candidate_env.stage(home,"trial")
        def go(i):
            proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",driver,home,str(i)],cwd=home,capture_output=True)
            end=dict(code=proc.returncode,finished=f.now(),stderr=proc.stderr.decode("utf8","replace"))
            f.atomic(out/("lane-"+str(i)+".json"),f.encoded(end))
            if proc.returncode:raise RuntimeError(end["stderr"][-1150:])
        with ThreadPoolExecutor(4) as pool:list(pool.map(go,range(4)))
    rows=[]
    for raw in sorted(out.glob("*.json")):
        if len(raw.stem)!=64:continue
        row=f.read(raw)
        rows.append({k:row[k] for k in ("task","variant","seed","model_pin","control","joint")}|{"raw":f.ref(raw)})
    assert len(rows)==len({(v["task"],v["variant"],v["seed"]) for v in rows})==42*len(routes)
    f.atomic(out/"result.json",f.encoded(dict(protocol=f.ref(p),rows=rows,results={t:dict(keys=42,
        control=sum(r["control"] for r in rows if r["task"]==t),joint=sum(r["joint"] for r in rows if r["task"]==t)) for t in routes})))
