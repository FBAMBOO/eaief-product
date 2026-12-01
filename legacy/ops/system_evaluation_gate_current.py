"""Replay gate/context cells whose generated task identities or affected gate functions changed."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_post_018 import f,CAND,source,BASE
import system_evaluation_gate_shards as stages
import system_evaluation_budget_context_shards as contexts

def run(group,home=None,lane=None):
    key={"stage":"hard-conditional-shards","context":"budget-context-shards"}[group]
    engine=stages if group=="stage" else contexts;prior=BASE/(key+"-016-r2");out=BASE/(key+"-018")
    if home:
        engine.study.folder=source.folder;engine.OUT=out;engine.operate(home,lane);return
    out.mkdir(exist_ok=True)
    p=out/"protocol.json";frozen=f.read(prior/"protocol.json")
    reg=dict(frozen,registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),candidate=f.ref(CAND),original=f.ref(prior/"protocol.json"),
        source=f.ref(source.folder("fixed")/"result.json"),extension=f.ref(Path(__file__).resolve()),driver=f.ref(Path(engine.__file__).resolve()))
    if p.exists():assert f.read(p)==reg
    else:f.atomic(p,f.encoded(reg))
    if (out/"result.json").is_file():return
    with TemporaryDirectory(prefix="e3-postgate18-") as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=CAND;f.candidate_env.stage(home,"trial")
        def one(i):
            start=f.now();proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,group,home,str(i)],cwd=gettempdir(),capture_output=True)
            f.atomic(out/("lane-"+str(i)+".json"),f.encoded(dict(start=start,end=f.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
            if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-850:])
        with ThreadPoolExecutor(2) as pool:list(pool.map(one,range(4)))
    rows=[]
    for path in sorted(out.glob("*.json")):
        if len(path.stem)!=64:continue
        v=f.read(path);rows.append({k:v[k] for k in ("task","variant","seed","control","joint","model_pin")}|{"raw":f.ref(path)})
    assert len({(r["task"],r["variant"],r["seed"]) for r in rows})==len(rows)==84
    f.atomic(out/"result.json",f.encoded(dict(protocol=f.ref(p),rows=rows,results={t:dict(keys=42,control=sum(r["control"] for r in rows if r["task"]==t),
        joint=sum(r["joint"] for r in rows if r["task"]==t)) for t in reg["routes"]})))
if __name__=="__main__":
    if len(sys.argv)>2:run(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]))
    else:run(sys.argv[1])
