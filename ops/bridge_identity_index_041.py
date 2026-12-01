"""Provide the previously registered historical panel path to the minimal in-memory worker."""
from pathlib import Path
import runpy
import subprocess
import sys

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
from verify_system_reuse import OUT,ref,read,checked
from verify_system_root_causes_025 import immutable

area=OUT.parent/"remediation-041/identity-regression"
shim=HERE.with_name("isolated_identity_index_041.py")
historical=OUT.parent/"remediation-040/identity-transfer"
if not (area/"retry-003-registration.json").exists():
    assert not (area/"041/lane-0.sqlite").exists() and not list((area/"resources").glob("*.json"))
    log=(area/"native.log").read_bytes();assert b"NameError: name 'HISTORY' is not defined" in log
    failure=area/"failure-003.log";failure.write_bytes(log)
    immutable(area/"retry-003-registration.json",dict(adapter=ref(HERE),previous=ref(area/"retry-002-registration.json"),
        loader=ref(shim),panel=ref(historical/"blind/commitment.json"),failure=ref(failure),initial_model_calls=0))
binding=read(area/"retry-003-registration.json");assert binding["adapter"]==ref(HERE) and checked(binding["loader"])==shim
if sys.argv[1:2]==["worker"]:
    runpy.run_path(str(shim),run_name="__main__",init_globals={"HISTORY":historical})
else:
    import run_identity_index_041 as driver
    class Launch:
        @staticmethod
        def run(argv,**kwargs):
            assert argv[-3:-1]==[driver.SELF,"worker"]
            return subprocess.run([*argv[:-3],HERE,*argv[-2:]],**kwargs)
    driver.subprocess=Launch
    print(immutable(area/"retry-003-completion.json",dict(retry=ref(area/"retry-003-registration.json"),native=driver.run())))
