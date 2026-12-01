"""Reopen the historical snapshots, sealed candidates, and observed native check_base selections."""
from pathlib import Path
import json
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_release_025 import CHOICES, LOCK, WS, paths
from verify_system_reuse import ROOT, checked, digest, read, ref
from verify_system_root_causes_025 import immutable

BASE = paths("036")[0].parent / "remediation-036"
ROLLBACK = BASE / "workspace-rollback"
HOST = "tests/context/native_model.py"
REPORT = "tests/engineering/reports.py"
HISTORICAL_REPORT = Path(LOCK).with_name("reviewed_reports.py").as_posix()


def retarget_lock(launcher, before, after):
    old = digest(before).encode()
    assert launcher.count(old) == 1
    return launcher.replace(old, digest(after).encode())


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def verify():
    summary = read(ROLLBACK / "independent-review.json")
    event = read(checked(summary["selection"]))
    gate = read(checked(event["gate"]))
    previous = read(checked(event["completed_observer_repair"]))
    pre = read(checked(previous["preflight"]))
    repaired = read(checked(previous["local_repair"]))
    assert summary["passed"] and previous["passed"] and gate["candidate"] == previous["candidate"] == event["experiment"]
    assert not gate["all_noninferior"] and all(v["paired_ci95"][0] < gate["margin"] for v in gate["regimes"].values())
    assert summary["preserved_archives"] == [event["stable"], event["experiment"]]
    snapshots = {}

    def capture(original_path, pointer, data):
        assert checked(pointer).read_bytes() == data
        snapshots[original_path, pointer["sha256"]] = pointer

    base = paths("034")[1]
    with ZipFile(base) as start, ZipFile(checked(event["stable"])) as stable, ZipFile(checked(event["experiment"])) as study:
        accepted, rejected = stable.read(CHOICES), study.read(CHOICES)
        assert accepted != rejected and accepted == start.read(CHOICES)
        underlying = start.read(LOCK)
        manifest = json.loads(underlying)
        assert manifest["added"][CHOICES] == digest(accepted)
        manifest["added"][CHOICES] = digest(rejected)
        initial_lock = encode(manifest)
        initial_ws = retarget_lock(start.read(WS), underlying, initial_lock)
        for source, link, data in ((LOCK, pre["prior_lock"], initial_lock), (WS, pre["prior_workspace"], initial_ws)):
            assert link["path"] == source and digest(data) == link["sha256"]
            capture(source, ref(ROLLBACK / "pre-observer" / Path(source).name), data)
        saved = start.read(REPORT)
        active = subprocess.check_output(["git", "show", pre["observer_commit"] + ":" + REPORT], cwd=ROOT)
        assert digest(saved) == pre["historical_sha256"] != pre["development_sha256"] == digest(active)
        assert saved == stable.read(REPORT) == study.read(REPORT)
        reviewed_host = Path(LOCK).with_name("reviewed_native_model.py").as_posix()
        host_sha = digest(stable.read(reviewed_host))
        original_manifest = start.read("integrations/20261126/W12-T08-context-v2/build.json")
        assert manifest["base_sha256"] == digest(original_manifest)
        assert json.loads(original_manifest)["base_components"][HOST] == event["host"]["sha256"] == host_sha == digest(study.read(reviewed_host))
    manifest["replacements"][REPORT] = dict(reviewed_file=Path(HISTORICAL_REPORT).name,
        reviewed_sha256=digest(saved), development_sha256=digest(active))
    assert HOST not in manifest["replacements"]
    prior_lock = encode(manifest)
    prior_ws = retarget_lock(initial_ws, initial_lock, prior_lock)
    manifest["added"][CHOICES] = digest(accepted)
    stable_lock = encode(manifest)
    final_ws = retarget_lock(prior_ws, prior_lock, stable_lock)
    for stage, files in (("prior", (rejected, prior_lock, prior_ws)), ("restored", (accepted, stable_lock, final_ws))):
        for name, data in zip((CHOICES, LOCK, WS), files, strict=True):
            capture(name, event[stage][name], data)
    assert summary["stable_choice_sha256"] == digest(accepted)
    assert summary["final_pins"] == {name: dict(path=name, sha256=link["sha256"]) for name, link in event["restored"].items()}
    mismatched_then = []
    def historical(origin, name, link):
        assert link["path"] == name
        pointer = snapshots[name, link["sha256"]]
        mismatched_then.append(dict(receipt=origin, original_path=name, original_sha256=link["sha256"], snapshot=pointer))
    historical(previous["preflight"], LOCK, pre["prior_lock"])
    historical(previous["preflight"], WS, pre["prior_workspace"])
    historical(previous["local_repair"], LOCK, repaired["new_lock"])
    historical(previous["local_repair"], WS, repaired["new_workspace"])
    for stage, registration, receipts in (
        ("prior", previous["local_repair"], previous["workspace"]),
        ("restored", summary["selection"], summary["workspace"]),
    ):
        assert len(receipts) == 2
        for mode, pointer in enumerate(receipts):
            view = read(checked(pointer))
            assert view["reviewed"] is bool(mode) and view["passed"] and view["registration"] == registration
            expected = {LOCK: event[stage][LOCK]["sha256"], HOST: host_sha}
            if mode:
                expected[HISTORICAL_REPORT] = digest(saved)
            else:
                expected.update({CHOICES: event[stage][CHOICES]["sha256"], REPORT: digest(active)})
            assert view["picked"] == {name: dict(path=name, sha256=pin) for name, pin in expected.items()}
            if stage == "prior":
                for name in expected.keys() & {LOCK, CHOICES}:
                    historical(pointer, name, view["picked"][name])
    assert len(mismatched_then) == 7
    archives = [ref(base), *summary["preserved_archives"]]
    return immutable(BASE / "review/workspace-rollback.json", dict(program=ref(Path(__file__).resolve()), candidate=event["experiment"],
        rollback_summary=ref(ROLLBACK / "independent-review.json"), original_gate=event["gate"], package_lineage=archives,
        restored_choices_sha256=digest(accepted), observed_after_rollback=summary["workspace"],
        historical_workspace_refs=sorted(mismatched_then, key=lambda item: (item["receipt"]["path"], item["original_path"])),
        replayable_snapshots=[dict(original_path=n, original_sha256=h, snapshot=v) for (n, h), v in sorted(snapshots.items())],
        paired_mode_checks=4, passed=True))


if __name__ == "__main__":
    print(verify()["sha256"])
