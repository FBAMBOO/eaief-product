"""Run the original two-budget qualification through the corrected, cold-installable package."""
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_retrieval_gate_034 as previous
from system_choice_operations_025 import freeze, trial
from verify_system_reuse import checked, read, ref

AREA = trial.BASE / "remediation-035/gate"
ZIP = trial.BASE / "release-035/candidate/EAIEF-REF.zip"
PRIOR = trial.BASE / "remediation-034/gate"


def register():
    source = read(PRIOR / "registration.json")
    impact = read(ZIP.parent.parent / "impact.json")
    assert source["candidate"] == impact["parent"] and impact["candidate"] == ref(ZIP)
    tasks = read(checked(source["public_metadata"]))
    for mode in previous.gate.reference.MODES:
        (AREA / mode).mkdir(parents=True, exist_ok=True)
    public = AREA / "public-task-metadata.json"
    freeze(public, tasks)
    path = AREA / "registration.json"
    freeze(path, dict(source, candidate=ref(ZIP), registered_at=read(path)["registered_at"] if path.exists() else trial.stamp(),
        driver=ref(Path(__file__).resolve()), public_metadata=ref(public), parent_protocol=ref(PRIOR / "registration.json"),
        previous_gate=ref(PRIOR / "end.json"), installation_change=ref(ZIP.parent.parent / "impact.json")))
    return path, tasks


if __name__ == "__main__":
    os.environ["EAIEF_NATIVE_HOST_PROFILE"] = previous.PROFILE
    driver = previous.gate
    if sys.argv[1:2] == ["worker"]:
        mode, home, lane = sys.argv[2], Path(sys.argv[3]), int(sys.argv[4])
        sys.path.insert(0, str(home / "tests/context"))
        import native_model
        with ZipFile(ZIP) as z:
            assert Path(native_model.__file__).read_bytes() == z.read("tests/context/native_model.py")
        driver.reference.AREA, driver.reference.ZIP = AREA, ZIP
        driver.reference.worker(mode, home, lane)
    else:
        driver.AREA, driver.ZIP, driver.SELF, driver.register = AREA, ZIP, Path(__file__).resolve(), register
        driver.run()
