"""Check workspace registration against immutable candidate bytes without changing the working ledger."""
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import json
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from eaief.ui.demo import accepted_views

def test(out):
    out.mkdir(parents=True,exist_ok=False);checks=[]
    with TemporaryDirectory() as temp:
        home=Path(temp);folders=home/"evidence/admission/project-development/dispatch";folders.mkdir(parents=True)
        source=home/"src/eaief/ui/view_1/__init__.py";source.parent.mkdir(parents=True);source.write_bytes(b"test-only")
        def emit(path,data):
            path.write_bytes(json.dumps(data,sort_keys=True).encode())
            return sha256(path.read_bytes()).hexdigest()
        def stage(path=source.relative_to(home).as_posix(),node="W11-U01",status="ACCEPTED",component_pin=None):
            manifest=dict(node_id=node,components={path:component_pin or sha256(source.read_bytes()).hexdigest()})
            m=emit(folders/"subject",manifest)
            r=dict(subject_sha256=m,evidence={"subject":{"sha256":m,"path":"subject"}},status=status)
            p=emit(folders/"registry",{"records":{"W11-U01":r}})
            emit(folders/"current.json",{"registry":{"path":"registry","sha256":p}})
        def check(key,want):
            try:got=sorted(accepted_views(home))
            except (ValueError,OSError):got="refused"
            checks.append(dict(case=key,actual=got,expected=want,passed=got==want));assert got==want,checks[-1]
        stage();check("matched admitted bytes",["U01"])
        source.write_bytes(b"changed");check("modified implementation","refused")
        stage(status="READY");check("unreviewed target",[])
        stage(node="W11-U03");check("cross-bound target","refused")
        stage();(folders/"subject").write_bytes(b"{}");check("changed subject","refused")
        stage();(folders/"registry").write_bytes(b"{}");check("changed registry","refused")
        stage(path="src/other.py");check("missing view module","refused")
        stage(component_pin="0"*64);check("self-consistent receipt, unverified bytes","refused")
    (out/"checks.json").write_text(json.dumps(checks,indent=2),"utf8")
    print(len(checks))
if __name__=="__main__":test(Path(sys.argv[1]).resolve())
