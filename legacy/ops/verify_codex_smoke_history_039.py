"""Resolve historical Codex smoke input pins to the retained, as-executed bytes."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable


def verify():
    root=OUT.parent/"remediation-039/codex-mcp"
    smoke=root/"smoke/001"
    historical=ref(smoke/"registration.json");formal=ref(root/"run/001/registration.json")
    old=read(checked(historical));new=read(checked(formal))
    assert old["candidate"]==new["candidate"]
    mappings=[]
    for name in ("driver","guest","jail"):
        original=old[name];current=new[name];checked(current)
        frozen=ref(smoke/"as-executed"/Path(original["path"]).name)
        assert original["path"]==current["path"] and frozen["sha256"]==original["sha256"]!=current["sha256"]
        mappings.append(dict(recorded_path=original["path"],recorded_sha256=original["sha256"],as_executed=frozen,formal=current))
    return immutable(smoke/"retained-inputs.json",dict(program=ref(Path(__file__).resolve()),smoke=historical,formal=formal,mappings=mappings,
        scope="Recover the exact three smoke programs after the same workspace paths acquired their formal-run revisions."))


if __name__=="__main__":print(verify())
