"""Record filesystem, network and process operations from the pinned isolated decision runner."""
from hashlib import sha256
from pathlib import Path
import json
import os
import runpy
import sys

ROOT=Path(__file__).resolve().parents[2]
runner=ROOT/"tests/gates/discovery/observe.py"
pin=lambda p:sha256(p.read_bytes()).hexdigest()


def run(verified,commitment,inputs,out):
    result=out/"execution"
    out.mkdir(parents=True,exist_ok=False)
    definition=json.loads((ROOT/"evidence/W05-T03/candidate-001/subject.json").read_bytes())
    files={Path(verified)/"E2/reasoning/candidate.py",commitment,inputs}
    for name,h in definition["components"].items():
        component=ROOT/name
        assert pin(component)==h
        files.add(component.resolve())
    runtime=Path(os.__file__).resolve().parent if hasattr(os,"__file__") else Path(sys.base_prefix).resolve()
    allowed_runtime={Path(sys.executable).resolve().parent,Path(sys.base_prefix).resolve(),runtime}
    original=[]
    active=True
    def audit(event,args):
        if not active:return
        category=None
        detail=None
        permitted=True
        if event=="open" and isinstance(args[0],(str,bytes)):
            path=Path(os.fsdecode(args[0])).resolve()
            writing=bool(args[2] & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC))
            category="file-write" if writing else "file-read"
            permitted=(path.is_relative_to(result) if writing else path in files or path.is_relative_to(result)
                       or any(path.is_relative_to(r) for r in allowed_runtime))
            detail=path.name
        elif event in ("socket.connect","socket.bind","subprocess.Popen","os.system","os.remove","os.rename","os.rmdir"):
            category=event
            permitted=False
        elif event=="os.mkdir":
            target=Path(args[0]).resolve()
            category="mkdir";detail=target.name
            permitted=target.is_relative_to(result)
        if category:
            original.append(dict(category=category,reference=detail,permitted=permitted))
            if not permitted:
                raise PermissionError("Operation outside independent replay: "+str(detail or category))
    sys.addaudithook(audit)
    try:
        sys.argv=[str(runner),str(verified),str(commitment),str(inputs),str(result)]
        runpy.run_path(str(runner),run_name="__main__")
    finally:
        active=False
        (out/"io.json").write_bytes(json.dumps(original,indent=2).encode()+b"\n")


if __name__=="__main__":run(*(Path(x).resolve() for x in sys.argv[1:]))
