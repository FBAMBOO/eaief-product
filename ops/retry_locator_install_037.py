"""Preserve the failed first launch and rerun the same two isolated lifecycle probes."""
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_trace_release import install, paths
from system_choice_operations_025 import trial
from verify_system_reuse import read, ref
from verify_system_root_causes_025 import immutable

area, archive = paths("037")
old = area/"installation/037/registered"
GROUP="037-attempt-002"
reg = area.parent/"remediation-037/installation/retry-registration.json"


def run():
    assert not (old/"complete.json").exists()
    snapshot=read(old/"before-close.json")
    roots=[x["pid"] for x in snapshot["clusters"]]
    apparent=next(p for p in snapshot["processes"] if p["pid"]==35260)
    launcher=area.parents[3]/"tests/reference_revision/launcher_shutdown.py"
    assert set(roots).isdisjoint([35260]) and apparent["ppid"]==27516
    immutable(reg,dict(registered=read(reg)["registered"] if reg.exists() else trial.stamp(),program=ref(Path(__file__).resolve()),
        candidate=ref(archive),failed_artifacts={p.name:ref(p) for p in old.iterdir() if p.is_file()},registered_cluster_pids=roots,
        first_exit="Origin run exited 1 at launcher_shutdown.py line 183 with observed-live postgres PID 35260 and nine descendants. The five registered private postmaster identities omit 35260. The first run has no passing completion receipt.",observed_process=apparent,
        method="Rerun both ordinary cold launches unchanged under a fresh evidence group. First-run observations are retained."))
    os.environ["EAIEF_LAUNCH_RESULT_GROUP"]=GROUP
    install("037")


if __name__=="__main__":run()
