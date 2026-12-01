"""Recover the sealed identity study by omitting an unused offline-only import in its child."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve()
ORIGINAL=HERE.with_name("run_identity_index_041.py")
sys.path.insert(0,str(HERE.parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041/identity-regression"


def register():
    reg=read(AREA/"registration.json")
    assert reg["program"]==ref(ORIGINAL)
    fail=AREA/"failure-001.log"
    if not fail.exists():
        assert not (AREA/"041/lane-0.sqlite").exists() and not (AREA/"resources").exists()
        failure=(AREA/"native.log").read_bytes()
        assert b"No module named 'win32crypt'" in failure and b"from verify_system_budget_seal_029 import TOKENIZER" in failure
        fail.write_bytes(failure)
    return immutable(AREA/"retry-registration.json",dict(program=ref(HERE),original=reg["program"],
        protocol=ref(AREA/"registration.json"),failure=ref(fail),changed_keys=108,initial_native_calls=0,
        change="The sealed worker does not call prepare() or the offline tokenizer constant. Skip precisely that offline-only import in the minimal child interpreter; preserve all bytes of the registered worker, retrieval, content, resources, native calls and scorer."))


if __name__=="__main__":
    retry=register()
    if sys.argv[1:2]==["worker"]:
        src=checked(read(checked(retry))["original"]).read_text(encoding="utf8")
        needle="from verify_system_budget_seal_029 import TOKENIZER"
        assert src.count(needle)==1 and sys.argv[1]=="worker"
        scope={"__file__":str(ORIGINAL),"__name__":"__main__"}
        exec(compile(src.replace(needle,"# unused in isolated regression worker"),str(ORIGINAL),"exec"),scope)
    else:
        import run_identity_index_041 as driver
        class ChildLaunch:
            @staticmethod
            def run(argv,**kwargs):
                assert argv[-3:-1]==[ORIGINAL,"worker"]
                return subprocess.run([*argv[:-3],HERE,*argv[-2:]],**kwargs)
        driver.subprocess=ChildLaunch
        native=driver.run()
        print(immutable(AREA/"retry-completion.json",dict(retry=retry,native=native)))
