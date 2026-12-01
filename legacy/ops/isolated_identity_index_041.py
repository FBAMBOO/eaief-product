"""Load only the registered worker function and its declared dependencies in the minimal child."""
import ast
import os
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve()
SELF=HERE.with_name("run_identity_index_041.py")
sys.path.insert(0,str(HERE.parent))
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable
AREA=OUT.parent/"remediation-041/identity-regression"


def register():
    report=AREA/"retry-002-registration.json"
    reg=read(AREA/"registration.json")
    assert reg["program"]==ref(SELF)
    if report.exists():
        r=read(report);assert r["program"]==ref(HERE) and r["worker"]==reg["generated_worker"]
        checked(r["failure"]);return ref(report)
    assert not (AREA/"041/lane-0.sqlite").exists() and not (AREA/"resources").exists()
    fail=AREA/"failure-002.log";contents=(AREA/"native.log").read_bytes()
    assert b"from verify_system_policy_seal import wire, now" in contents and contents.count(b"ModuleNotFoundError")>=2
    fail.write_bytes(contents)
    return immutable(report,dict(program=ref(HERE),parent=reg["program"],worker=reg["generated_worker"],
        first_retry=ref(AREA/"retry-registration.json"),failure=ref(fail),initial_native_calls=0,
        change="Load only the unmodified worker function in the original minimal service interpreter, using its actual original installed runtime modules. Excludes imports used only in the preparation and scoring process."))


if __name__=="__main__":
    proof=register()
    if sys.argv[1:2]==["worker"]:
        import run_identity_transfer_040 as prior
        from line_index_041 import index_records
        from line_index_projection_041 import install
        from system_capability_gate_037 import bind_host
        source=checked(read(checked(proof))["parent"]).read_bytes()
        (fn,)=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=="worker"]
        exec(compile(ast.Module(body=[fn],type_ignores=[]),str(SELF),"exec"),globals())
        worker(Path(sys.argv[2]).resolve())
    else:
        import run_identity_index_041 as driver
        class Launch:
            @staticmethod
            def run(argv,**kwargs):
                assert argv[-3:-1]==[SELF,"worker"]
                return subprocess.run([*argv[:-3],HERE,*argv[-2:]],**kwargs)
        driver.subprocess=Launch
        native=driver.run()
        print(immutable(AREA/"retry-002-completion.json",dict(retry=proof,native=native)))
