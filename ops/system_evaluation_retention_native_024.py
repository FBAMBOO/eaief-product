"""Bind the actual current receipt digests to knowledge, retention and scoring operations."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_business_native_024 as common
import system_evaluation_host_replica_shards as replicas
import system_evaluation_b24 as scoring
import system_evaluation_cell_runner as cells
f=common.f
BASE=common.BASE
C=common.current
HERE=Path(__file__).resolve()
w=common.earlier.workflows
NAMES={"knowledge":"knowledge-workflow","replicas":"replica-workflow","scoring":"B24-workflow"}


def folder(g):return BASE/(NAMES[g]+"-024")


def runner(g,home):
    out=folder(g)
    if g=="knowledge":
        f.OUT=C.folder("fixed");w.knowledge.OUT=out;w.knowledge.execute(home)
    elif g=="scoring":
        scoring.OUT=out;scoring.study.folder=C.folder;scoring.execute(home)
    else:
        sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/knowledge")]
        import eaief
        eaief.__path__=[str(home/"src/eaief")]
        replicas.OUT=out;cells.study.folder=C.folder
        for lane in range(4):
            for row in cells.source_rows(out,lane):replicas.replica(home,row)


def parent(g):
    out=folder(g);out.mkdir(exist_ok=True)
    if (out/"result.json").exists():return
    previous=BASE/({"knowledge":"knowledge-workflow-018","scoring":"B24-workflow-018","replicas":"host-replica-shards-016-r2"}[g])/"protocol.json"
    earlier=f.read(previous);p=out/"protocol.json";prep=earlier.get("option_operations")
    if g=="knowledge" and not prep:
        old=f.read(BASE/"knowledge-workflow-016-r2/protocol.json");prep=old["option_operations"]
    reg=dict(registered_at=f.now(),candidate=f.ref(C.PKG),model=f.ref(C.folder("fixed")/"result.json"),prior=f.ref(previous),mode=g,driver=f.ref(HERE),
       executor=f.ref(Path({"knowledge":w.knowledge.__file__,"scoring":scoring.__file__,"replicas":replicas.__file__}[g]).resolve()),
       scope="Use current native fixed-budget row identity and the original authorized source fixtures on actual current product.")
    if g=="knowledge":reg["option_operations"]=prep
    elif g=="replicas":reg["routes"]={"T-AC-16":earlier["routes"]["T-AC-16"]}
    else:reg["options"]=earlier["options"]
    if p.exists():reg["registered_at"]=f.read(p)["registered_at"];assert f.read(p)==reg
    else:common.once(p,reg)
    with TemporaryDirectory(prefix="e3-current-objects-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=C.PKG;f.candidate_env.stage(home,"trial");start=f.now()
        proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",HERE,"child",g,home],cwd=home,capture_output=True)
        f.atomic(out/"worker.log",proc.stdout+proc.stderr);proc.check_returncode();common.once(out/"execution.json",dict(start=start,end=f.now()))
    if g=="knowledge":data=w.verify_knowledge(out)
    elif g=="replicas":
        allrows=[]
        for pth in sorted(out.glob("*.json")):
            if len(pth.stem)!=64:continue
            r=f.read(pth);allrows.append({k:r[k] for k in ("task","variant","seed","model_pin","control","joint")}|dict(raw=f.ref(pth)))
        assert len(allrows)==42
        data=dict(rows=allrows)
    else:
        data=f.read(out/"raw.json");assert len(data["rows"])==42;data={"rows":data["rows"],"raw":f.ref(out/"raw.json")}
    common.once(out/"result.json",dict(candidate=f.ref(C.PKG),protocol=f.ref(p),execution=f.ref(out/"execution.json"),**data))


if __name__=="__main__":
    if sys.argv[1]=="child":runner(sys.argv[2],Path(sys.argv[3]))
    else:parent(sys.argv[1])
