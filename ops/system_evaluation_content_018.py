"""Bind content-addressed post-processing input to the new model observation, then reopen native effects."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_workflows_016 as chain
import system_evaluation_b24 as scoring
from system_evaluation_post_018 import CAND,f,BASE,source

def run(group,home=None):
    out=BASE/(("B24" if group=="scoring" else "knowledge")+"-workflow-018")
    old=BASE/(("B24" if group=="scoring" else "knowledge")+"-workflow-016-r2")
    if home:
        if group=="knowledge":
            chain.knowledge.OUT=out;f.OUT=source.folder("fixed");chain.knowledge.execute(home)
        else:
            scoring.OUT=out;scoring.study.folder=source.folder;scoring.execute(home)
        return
    out.mkdir(exist_ok=True);p=out/"protocol.json";previous=f.read(old/"protocol.json")
    reg=dict(previous,candidate=f.ref(CAND),model_execution=f.ref(source.folder("fixed")/"result.json"),parent_protocol=f.ref(old/"protocol.json"),
        driver=f.ref(Path(__file__).resolve()),registered_at=f.read(p)["registered_at"] if p.exists() else f.now())
    if p.exists():assert f.read(p)==reg
    else:f.atomic(p,f.encoded(reg))
    if (out/"result.json").is_file():return
    with TemporaryDirectory(prefix="e3-rebind018-") as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=CAND;f.candidate_env.stage(home,"trial")
        start=f.now();proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,group,home],cwd=gettempdir(),capture_output=True)
    f.atomic(out/"execution.json",f.encoded(dict(start=start,end=f.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
    if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-850:])
    if group=="knowledge":result=chain.verify_knowledge(out)
    else:
        rows=f.read(out/"raw.json")["rows"]
        result=dict(raw=f.ref(out/"raw.json"),keys=len(rows),controls=sum(r["controls"] for r in rows),guarded=sum(r["proposal_guard"] for r in rows),joint=sum(r["joint"] for r in rows))
    f.atomic(out/"result.json",f.encoded(dict(protocol=f.ref(p),execution=f.ref(out/"execution.json"),**result)))
if __name__=="__main__":run(sys.argv[1],Path(sys.argv[2]) if len(sys.argv)>2 else None)
