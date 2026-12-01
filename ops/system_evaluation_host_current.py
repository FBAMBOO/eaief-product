"""Observe remaining 018 host deliveries whose request identity incorporates the new model row digest."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_post_018 as rerun
f=rerun.f;OUT=rerun.BASE/"host-bound-018"
def run(home=None,lane=None):
    if home:
        sys.path[:0]=[str(home),str(home/"src")]
        import eaief
        eaief.__path__=[str(home/"src/eaief")]
        rows=f.read(OUT/"jobs.json")[lane::4]
        for v in rows:v["started"]=f.now()
        rerun.host.OUT=OUT;rerun.host.host_cells(home,rows);return
    OUT.mkdir(exist_ok=True);p=OUT/"protocol.json";old=rerun.OLD["host"]/"protocol.json";previous=f.read(old)
    reg=dict(registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),prior=f.ref(old),candidate=f.ref(rerun.CAND),model=f.ref(rerun.source.folder("fixed")/"result.json"),
        routes=previous["routes"]["T-AC-14"],driver=f.ref(Path(__file__).resolve()),executor=f.ref(Path(rerun.host.__file__).resolve()),observed_single=f.ref(rerun.area("host")/"result.json"),
        scope="The request key uses the model receipt digest. Reissue remaining observed choices with their own 018 delivery key; retain earlier separately measured unknown-ack cell.")
    if p.is_file():assert f.read(p)==reg
    else:f.atomic(p,f.encoded(reg))
    if (OUT/"result.json").is_file():return
    k="remaining_host";rerun.WANTED[k]={"T-AC-14"}
    observed={v["model_pin"] for v in f.read(rerun.area("host")/"result.json")["rows"]}
    jobs=[r for r in rerun.decisions(k) if r["model_pin"] not in observed];assert len(jobs)==41
    for r in jobs:r["route"]=reg["routes"][r["selected"]]
    f.atomic(OUT/"jobs.json",f.encoded(jobs))
    with TemporaryDirectory(prefix="e3host18-") as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=rerun.CAND;f.candidate_env.stage(home,"trial")
        def launch(i):
            start=f.now();proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,home,str(i)],cwd=gettempdir(),capture_output=True)
            f.atomic(OUT/("lane-"+str(i)+".json"),f.encoded(dict(start=start,finished=f.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
            if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-900:])
        with ThreadPoolExecutor(2) as pool:list(pool.map(launch,range(4)))
    rows=f.read(rerun.area("host")/"result.json")["rows"]
    for pth in OUT.glob("*.json"):
        if len(pth.stem)!=64:continue
        v=f.read(pth);rows.append({k:v[k] for k in ("task","variant","seed","control","joint","model_pin")}|{"raw":f.ref(pth)})
    assert len(rows)==len({(r["variant"],r["seed"]) for r in rows})==42
    f.atomic(OUT/"result.json",f.encoded(dict(protocol=f.ref(p),rows=rows,control=sum(r["control"] for r in rows),joint=sum(r["joint"] for r in rows))))
if __name__=="__main__":run(Path(sys.argv[1]),int(sys.argv[2])) if len(sys.argv)==3 else run()
