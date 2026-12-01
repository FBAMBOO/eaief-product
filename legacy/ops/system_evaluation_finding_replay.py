"""Verify or replay a registered gate finding in a fresh candidate installation."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_gate_findings as trial
import system_evaluation_f14_roles as roles

def exercise(home,out,node):
    trial.OUT=out/"main";trial.OUT.mkdir();oracle=trial.OUT/"oracle.json"
    oracle.write_bytes((trial.f.ROOT/"evidence/system-revision/005/findings/gate-findings-018/run-001/oracle.json").read_bytes())
    trial.evaluate(home)
    result={node:trial.f.read(trial.OUT/"checks.json")[node]}
    if node=="W12-F14":
        roles.OUT=out/"roles";roles.OUT.mkdir();roles.exercise(home)
        result["roles"]=trial.f.read(roles.OUT/"checks.json")
    counts={n:dict(total=len(r),matching=sum(v["observed"]==v["expected"] for v in r)) for n,r in result.items()}
    print(json.dumps(counts))
    return all(s["total"]==s["matching"] for s in counts.values())

def verify(node,replay):
    f=trial.f;reference=f.ROOT/"tests/regressions"/node.replace("W12-F","FND-")/"reference-018.json"
    spec=f.read(reference);assert spec["node"]==node and f.ref(trial.CAND)==spec["candidate"]
    for material in spec["archived_materials"]:
        assert f.ref(f.ROOT/material["path"])==material
    data=f.read(trial.OUT/"checks.json")[node]
    assert all(r["expected"]==r["observed"] for r in data)
    if node=="W12-F14":assert all(r["expected"]==r["observed"] for r in f.read(roles.OUT/"checks.json"))
    if replay:
        with TemporaryDirectory(prefix="e3f4-check-") as temp:
            root=Path(temp).resolve();home=root/"install";home.mkdir();out=root/"results";out.mkdir()
            f.candidate_env.CANDIDATE=trial.CAND;f.candidate_env.stage(home,"trial")
            subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,"--worker",home,out,node],check=True,cwd=gettempdir())
    print(node,"verified",spec["candidate"]["sha256"])
if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--worker":
        sys.exit(0 if exercise(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4]) else 1)
    cli=argparse.ArgumentParser();cli.add_argument("node",choices=trial.KEYS);cli.add_argument("--replay",action="store_true");args=cli.parse_args()
    verify(args.node,args.replay)
