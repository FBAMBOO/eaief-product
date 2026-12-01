"""Resume the preregistered receiver after fixing the isolated worker's import path."""
from pathlib import Path
import subprocess
import sys
import sysconfig

sys.path.insert(0,str(Path(__file__).resolve().parent))
if sys.argv[1:2]==["worker"]:
    sys.path.append(sys.argv[2])
from run_report_delta_receiver_037 import RUN, TABLES, LAKE, SELF as DRIVER, receiver
from run_report_delta_publisher_037 import now
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def main():
    first=ref(RUN/"registration.json")
    assert read(checked(first))["driver"]==ref(DRIVER)
    authorized=ref(RUN/"authorized.json")
    first_log=ref(RUN/"stdout.log")
    assert b"No module named 'jsonschema'" in checked(first_log).read_bytes()
    assert len(read(checked(authorized)))==66
    plan=RUN/"retry-registration.json"
    if not plan.exists():
        assert not list(TABLES.rglob("*.parquet"))
    initial=read(checked(first))
    registration=immutable(plan,dict(registered_at=read(plan)["registered_at"] if plan.exists() else now(),
        candidate=initial["candidate"],dataset=initial["dataset"],driver=ref(Path(__file__).resolve()),
        initial=first,unchanged_worker=ref(DRIVER),diagnostic=first_log,authorized=authorized,
        rule=initial["rule"],repair="Add the existing controller Python library directory after the qualified Delta worker's site packages."))
    end=RUN/"end.json"
    if end.exists():
        previous=read(end)
        assert previous["registration"]==registration
        for item in [previous["observations"],*previous["physical_files"]]:
            checked(item)
        return ref(end)
    start=now()
    with (RUN/"retry-stdout.log").open("ab") as log:
        subprocess.run([LAKE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",sysconfig.get_path("purelib")],
                       stdout=log,stderr=subprocess.STDOUT,check=True,timeout=240)
    return immutable(end,dict(registration=registration,candidate=initial["candidate"],started_at=start,ended_at=now(),
        authorized=authorized,observations=ref(RUN/"observations.json"),physical_files=[ref(p) for p in sorted(TABLES.rglob("*")) if p.is_file()]))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        receiver()
    else:
        print(main())
