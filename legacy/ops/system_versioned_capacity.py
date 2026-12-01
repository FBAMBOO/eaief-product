"""Measure the original four local controller profiles on the selected installed candidate."""
from datetime import datetime,timezone
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_operations as trial
from system_source_acceptance import BASE as RUN,read,ref
from system_trace_release import paths

SELF=Path(__file__).resolve()
PREVIOUS=trial.OUT/"015/protocol.json"
REGISTRATION_KEYS={"candidate","runner","original_protocol","workload_runner","equivalent_workload_and_limits","version"}


def select(version):
    base,pkg=paths(version)
    trial.OUT,trial.ZIP,trial.SCRIPT=base/"capacity",pkg,SELF
    return base,pkg


def run(version):
    base,pkg=select(version)
    frozen=read(PREVIOUS);book=read(RUN/"dispatch/current.json")["ledger"];current=read(trial.ROOT/book["path"])
    scoped=current["nodes"]["S-SCOPE-W13-T03"];assert scoped["state"]=="AUTO_ADMITTED" and current["reference_candidate"]==ref(pkg)
    target=trial.OUT/"protocol.json";trial.OUT.mkdir(exist_ok=True)
    plan=trial.protocol()
    assert {k:v for k,v in frozen.items() if k not in REGISTRATION_KEYS}=={k:v for k,v in plan.items() if k not in REGISTRATION_KEYS}
    plan.update(original_protocol=ref(PREVIOUS),workload_runner=ref(Path(trial.__file__)),version=version,
                ledger=book,scope=scoped["receipt"],registered_at=read(target)["registered_at"] if target.exists() else datetime.now(timezone.utc).isoformat(),
                authorized_observation="Local controller capacity, restart, database backup and in-process cost. Formal W13 admission still follows the full dependencies.")
    if not target.exists():trial.save(target,plan)
    assert read(target)==plan
    trial.protocol=lambda:plan
    trial.execute()


if __name__=="__main__":
    if sys.argv[1]=="worker":
        phase,mode,work,dest,port=sys.argv[2:];folder=Path(dest).resolve()
        version=read(folder.parents[1]/"protocol.json")["version"]
        select(version);assert folder.parents[1]==trial.OUT
        trial.worker(phase,mode,Path(work),folder,int(port))
    else:run(sys.argv[1])

