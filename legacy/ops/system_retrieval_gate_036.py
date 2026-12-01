"""Run the source-first candidate on every original case, with frozen budgets and native controls."""
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_reference_gate_035 import previous, trial, checked, freeze, read, ref

AREA = trial.BASE / "remediation-036/gate"
ZIP = trial.BASE / "release-036/candidate/EAIEF-REF.zip"
PRIOR = trial.BASE / "remediation-035/gate"
DEV = trial.BASE / "remediation-034/block-order-development/review.json"


def register():
    old = read(PRIOR / "registration.json")
    impact = read(ZIP.parent.parent / "impact.json")
    assert impact["parent"] == old["candidate"] and impact["candidate"] == ref(ZIP)
    with ZipFile(ZIP) as z:
        from hashlib import sha256
        assert sha256(z.read("src/eaief/context/choices.py")).hexdigest() == "9d247282c63734f547b118afec6f0677ff9421385a9d8cceb004ea42d2297205"
    for mode in previous.gate.reference.MODES:
        (AREA / mode).mkdir(parents=True, exist_ok=True)
    tasks = read(checked(old["public_metadata"]))
    public = AREA / "public-task-metadata.json"
    freeze(public, tasks)
    reg = AREA / "registration.json"
    freeze(reg, dict(old, candidate=ref(ZIP), driver=ref(Path(__file__).resolve()), development=ref(DEV),
        registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(), public_metadata=ref(public),
        parent_protocol=ref(PRIOR / "registration.json"), previous_gate=ref(PRIOR / "end.json"),
        installation_change=ref(ZIP.parent.parent / "impact.json"),
        method="Stage 036 and regenerate all original grants, SQL and requests. Only the two complete blocks of the ordinary multiline layout move. Preserve all 24 tasks, 3 seeds, 2 arms, both budgets and the original task-cluster interval."))
    return reg, tasks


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
