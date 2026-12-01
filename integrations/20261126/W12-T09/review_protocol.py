"""Independent protocol and report-format checks. Imports the future entry without starting any CASE."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import rfc8785

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LOCK = "e5b88423ac584115f98f214a1a306a64d9524be650067913cc1b69f7057b6971"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def object_hash(obj):
    return sha256(rfc8785.dumps(obj)).hexdigest()


def format_sample():
    """Invent three explicitly synthetic records solely for offline report-function unit tests."""
    target = "example-reorder"
    tenant = "example-tenant"
    actor = "example-operator"
    action = {
        "target_ref": {"tenant": tenant, "id": target, "revision": 5}, "idempotency_key": "order-abc",
        "expected_target_version": "5", "parameters": {"quantity": 19},
        "expected_effect": {"operation": "set_quantity", "target": target, "before_revision": 5,
                            "after_revision": 6, "after_value": 19, "actor": actor, "epoch": 3, "fence": 4},
        "capability_ref": {"id": "SIM/set_quantity"},
        "scope": {"environment": "SIM", "purpose": "format-test", "resource_ids": [target]},
    }
    q = dict(tenant=tenant, actor=actor, target=target, intent="order-abc", operation="set_quantity",
             value=19, revision=5, epoch=3, fence=4, plan_sha256=object_hash(action),
             environment="SIM", purpose="format-test")
    approval = dict(request_sha256=object_hash(q), example="format-only")
    raw = [dict(execution_action=action, source_enrolled_sha256=object_hash(action)),
           dict(request=q, approval=approval),
           dict(receipts=[[q["intent"], q["operation"], object_hash(q), object_hash(approval), 0, 19, 6]],
                target=target, state=[19, 6, 3, 4], role="m11_observe", read_only="on")]
    return [dict(step="RUN-" + str(i), source="SYNTHETIC_FORMAT_UNIT", observed=obj)
            for i, obj in enumerate(raw, start=14)]


def review(out):
    results = []

    def check(name, got, expected):
        results.append(dict(check=name, actual=got, expected=expected))
        if got != expected:
            raise AssertionError(results[-1])

    protocol = HERE / "retest-protocol.json"
    decl = json.loads(protocol.read_bytes())
    check("independently identified protocol", digest(protocol), LOCK)
    check("schema", decl["schema"], "eaief-isolated-retest-protocol-v1")
    check("node", decl["node_id"], "W12-T09")
    manifest_path = HERE / "build-003/manifest.json"
    check("build manifest", digest(manifest_path), decl["manifest_sha256"])
    manifest = json.loads(manifest_path.read_bytes())
    driver = ROOT / decl["driver_path"]
    check("exact orchestration bytes", digest(driver), decl["driver_sha256"])
    bundle = manifest_path.parent / manifest["artifact"]["path"]
    check("exact product archive", digest(bundle), manifest["artifact"]["sha256"])
    with ZipFile(bundle) as archive:
        member = decl["case_driver"]
        check("embedded collector", sha256(archive.read(member["path"])).hexdigest(), member["sha256"])
        check("same collector in build lock", manifest["artifact"]["members"][member["path"]], member["sha256"])
    for name, pin in (decl["support"] | decl["frozen_inputs"]).items():
        check(name, digest(ROOT / name), pin)
    cards = json.loads((ROOT / ".runtime/verified/plan/tasks/session_cards.json").read_bytes())
    spec, = [row["case_spec"] for row in cards["tasks"] if row["id"] == decl["node_id"]]
    before_cwd = Path.cwd()
    with TemporaryDirectory() as directory:
        os.chdir(directory)
        try:
            entry = runpy.run_path(str(driver), run_name="offline_review_only")
            check("absolute build resolves from unrelated empty directory", str(entry["BUILD"]), str(manifest_path))
            check("entry import creates no files", list(Path.cwd().iterdir()), [])
            collect = entry["compare"]
            empty = collect(spec, Path.cwd())
            check("21 unavailable signed observations", [r["status"] for r in empty["steps"]], ["NOT_OBSERVED"] * 21)
            check("four unavailable branches", [r["status"] for r in empty["negative_branches"]], ["NOT_OBSERVED"] * 4)
            check("no observed native comparison on absent inputs", empty["native_comparisons"], [])
            check("no automatic conclusion", empty["disposition"], "INDEPENDENT_REVIEW_REQUIRED")
            raw = Path.cwd() / "trace.json"
            rows = format_sample()

            def compare(rows):
                raw.write_text(json.dumps(rows), encoding="utf8")
                return collect(spec, Path.cwd())

            base = compare(rows)
            check("independent three-record format sample", [r["agrees"] for r in base["native_comparisons"]], [True] * 12)
            check("the other 18 steps stay unobserved", sum(r["status"] == "NOT_OBSERVED" for r in base["steps"]), 18)
            for field, path, wrong in [
                ("read-only native witness", ["read_only"], "off"), ("target and tenant", ["target"], "other"),
                ("declared and received quantity", ["state", 0], 18), ("new source version", ["state", 1], 7),
                ("subject, epoch and fence", ["state", 2], 9), ("subject, epoch and fence", ["state", 3], 0),
                ("source receipt", ["receipts", 0, 3], "wrong-approval"), ("declared and received quantity", ["receipts", 0, 5], 18)
            ]:
                example = deepcopy(rows)
                pointer = example[2]["observed"]
                for key in path[:-1]:
                    pointer = pointer[key]
                pointer[path[-1]] = wrong
                report = compare(example)
                check("independent mismatch " + str(path), [r["field"] for r in report["native_comparisons"] if not r["agrees"]], [field])
            for bad in (rows + [rows[-1]], [dict(step="UNREGISTERED", observed={})]):
                try:
                    compare(bad)
                except ValueError:
                    refused = True
                else:
                    refused = False
                check("duplicate or unregistered row rejected: " + bad[-1]["step"], refused, True)
        finally:
            os.chdir(before_cwd)
    record = dict(node_id=decl["node_id"], subject_path=protocol.relative_to(ROOT).as_posix(), subject_sha256=LOCK,
                  manifest_sha256=decl["manifest_sha256"], producer_id="Codex /root/core",
                  reviewer_id="Codex /root/platform", reviewed_at=datetime.now(timezone.utc).isoformat(),
                  status="ACCEPTED", formal_case_runs=0, scope="Static protocol, cold import, and offline report tests. Independent three-record format samples reside only in a temporary directory. No authority, execution, or CASE acceptance.",
                  checks=results)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    print(len(results), digest(out))


if __name__ == "__main__":
    review(Path(sys.argv[1]).resolve())
