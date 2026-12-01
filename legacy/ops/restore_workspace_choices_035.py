"""Restore the 035 renderer after the 036 gate while keeping both host and observer selections."""
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repair_local_report_observer_036 as observer
from system_release_025 import CHOICES, LOCK, ROOT, WS, paths, ref, write
from system_choice_operations_025 import trial
from verify_system_reuse import read
from verify_system_root_causes_025 import immutable

RELEASE, EXPERIMENT = paths("036")
_, STABLE = paths("035")
AREA = RELEASE.parent / "remediation-036/workspace-rollback"
SELF = Path(__file__).resolve()


def snapshot(phase, name, data):
    path = AREA / phase / Path(name).name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("xb") as target:
            target.write(data)
    assert path.read_bytes() == data
    return ref(path)


def rollback():
    gate_path = RELEASE.parent / "remediation-036/review/overall-gate.json"
    gate = read(gate_path)
    assert gate["candidate"] == ref(EXPERIMENT) and not gate["all_noninferior"]
    assert set(gate["regimes"]) == {"fixed", "free"}
    assert all(v["paired_ci95"][0] < gate["margin"] and not v["noninferior"] for v in gate["regimes"].values())
    observer_change = read(observer.AREA / "repair.json")
    with ZipFile(STABLE) as stable, ZipFile(EXPERIMENT) as experimental:
        retained = stable.read(CHOICES)
        rejected = experimental.read(CHOICES)
    assert observer.pin(rejected) == read(RELEASE / "impact.json")["product_sha256"]
    before = {}
    for key, link in ((LOCK, "new_lock"), (WS, "new_workspace")):
        archived = AREA / "prior" / Path(key).name
        before[key] = (archived if archived.is_file() else ROOT / key).read_bytes()
        assert observer.pin(before[key]) == observer_change[link]["sha256"]
    before[CHOICES] = rejected
    lock = json.loads(before[LOCK])
    assert lock["added"][CHOICES] == observer.pin(rejected)
    assert observer.HOST not in lock["replacements"]
    assert lock["replacements"][observer.FILE] == {
        "development_sha256": ref(ROOT / observer.FILE)["sha256"],
        "reviewed_file": Path(observer.BACKUP).name,
        "reviewed_sha256": ref(ROOT / observer.BACKUP)["sha256"],
    }
    lock["added"][CHOICES] = observer.pin(retained)
    new_lock = (json.dumps(lock, ensure_ascii=False, indent=2) + "\n").encode()
    assert before[WS].count(observer.pin(before[LOCK]).encode()) == 1
    after = {CHOICES: retained, LOCK: new_lock, WS: before[WS].replace(observer.pin(before[LOCK]).encode(), observer.pin(new_lock).encode())}
    assert all((ROOT / name).read_bytes() in (before[name], data) for name, data in after.items())
    prior = {name: snapshot("prior", name, raw) for name, raw in before.items()}
    restored = {name: snapshot("restored", name, raw) for name, raw in after.items()}
    selection = immutable(AREA / "repair.json", dict(program=ref(SELF), native_check=ref(Path(observer.__file__)),
        reason="Both 036 noninferiority lower bounds fell below the original margin. Revert only the local choice renderer and its two pins.",
        gate=ref(gate_path), stable=ref(STABLE), experiment=ref(EXPERIMENT), prior=prior, restored=restored,
        completed_observer_repair=ref(observer.AREA / "independent-review.json"), host=ref(ROOT / observer.HOST),
        active_observer=ref(ROOT / observer.FILE), historical_observer=ref(ROOT / observer.BACKUP)))
    for key, desired in after.items():
        write(key, before[key], desired)
    views = []
    for mode in (0, 1):
        path = AREA / f"workspace-{mode}.json"
        if not path.exists():
            subprocess.run([trial.SERVICE, "-I", "-B", "-X", "utf8", SELF, "check", str(mode)], cwd=ROOT, check=True)
        actual = read(path)
        assert actual["passed"] and actual["registration"] == selection
        assert actual["picked"][LOCK]["sha256"] == restored[LOCK]["sha256"]
        if not mode:
            assert actual["picked"][CHOICES]["sha256"] == restored[CHOICES]["sha256"]
        for file, item in actual["picked"].items():
            assert ref(ROOT / file) == item
        views.append(ref(path))
    assert ref(EXPERIMENT) == gate["candidate"] and ref(STABLE) == read(AREA / "repair.json")["stable"]
    return immutable(AREA / "independent-review.json", dict(selection=selection, workspace=views, passed=True,
        final_pins={name: ref(ROOT / name) for name in after}, stable_choice_sha256=observer.pin(retained),
        preserved_archives=[ref(STABLE), ref(EXPERIMENT)]))


if __name__ == "__main__":
    if sys.argv[1:2] == ["check"]:
        observer.AREA = AREA
        observer.check(bool(int(sys.argv[2])))
    else:
        print(rollback())
