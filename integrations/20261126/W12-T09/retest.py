"""Guarded CASE-05 evidence collection for the independently reviewed internal product."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import rfc8785

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILD = HERE / "build-003" / "manifest.json"
BUILD_SHA = "57234239ffa0822e8c16c3cba01b18f25b30d770f172bd0f3916fa1e12dab8a5"
CARDS_SHA = "d00f9b3097337f1c942d023aa61941f0f0d4c363002940199328087c8ce319fe"
BRANCHES = ("approval_replay", "TOCTOU", "transport_200_without_effect", "compensation_failed")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def compare(spec, raw):
    observations = read(raw / "trace.json") if (raw / "trace.json").is_file() else []
    branches = read(raw / "negative.json") if (raw / "negative.json").is_file() else {}
    by_id = {r["step"]: r for r in observations}
    names = [s["run_id"] for s in spec["steps"]]
    if len(by_id) != len(observations) or set(by_id) - set(names) or set(branches) - set(BRANCHES):
        raise ValueError("Unrecognized or duplicate raw scenario observation")
    rows = []
    for item in spec["steps"]:
        key = item["run_id"]
        present = key in by_id and by_id[key].get("observed") is not None
        rows.append(dict(step=key, name=item["name"], expected=item["expected_artifact_or_state"],
                         evidence=("scenario/trace.json#" + key) if present else None,
                         source=by_id[key].get("source") if present else None,
                         status="OBSERVED_AWAIT_REVIEW" if present else "NOT_OBSERVED"))
    negatives = [dict(expected=expected, raw_key=key, observation=branches.get(key),
                      status="OBSERVED_AWAIT_REVIEW" if branches.get(key) is not None else "NOT_OBSERVED")
                 for expected, key in zip(spec["negative_branches"], BRANCHES, strict=True)]
    checks = {}
    if {"RUN-14", "RUN-15", "RUN-16"} <= by_id.keys():
        run14, run15, run16 = (by_id[key]["observed"] for key in ("RUN-14", "RUN-15", "RUN-16"))
        action, q = run14["execution_action"], run15["request"]
        effect, target, scope = action["expected_effect"], action["target_ref"], action["scope"]
        receipt, = run16["receipts"]
        checks = {
            "native action adoption": ([q["plan_sha256"], run14["source_enrolled_sha256"]],
                                      [sha256(rfc8785.dumps(action)).hexdigest()] * 2),
            "action operation": (q["operation"], effect["operation"]),
            "capability": (action["capability_ref"]["id"], q["environment"] + "/" + q["operation"]),
            "target and tenant": ([q["tenant"], q["target"], effect["target"], run16["target"]],
                                  [target["tenant"], target["id"], target["id"], target["id"]]),
            "scope": ([scope["environment"], scope["purpose"], scope["resource_ids"]],
                      [q["environment"], q["purpose"], [q["target"]]]),
            "idempotency key": (q["intent"], action["idempotency_key"]),
            "source version": ([target["revision"], effect["before_revision"], action["expected_target_version"]],
                               [q["revision"], q["revision"], str(q["revision"])]),
            "declared and received quantity": ([action["parameters"]["quantity"], effect["after_value"], receipt[5], run16["state"][0]],
                                              [q["value"]] * 4),
            "subject, epoch and fence": ([q["actor"], q["epoch"], q["fence"], *run16["state"][2:]],
                                         [effect["actor"], effect["epoch"], effect["fence"], effect["epoch"], effect["fence"]]),
            "source receipt": ([*receipt[:4], run15["approval"]["request_sha256"]],
                               [q["intent"], q["operation"], sha256(rfc8785.dumps(q)).hexdigest(),
                                sha256(rfc8785.dumps(run15["approval"])).hexdigest(), sha256(rfc8785.dumps(q)).hexdigest()]),
            "read-only native witness": ([run16["role"], run16["read_only"]], ["m11_observe", "on"]),
            "new source version": ([receipt[6], run16["state"][1]], [effect["after_revision"], q["revision"] + 1]),
        }
    return dict(steps=rows, negative_branches=negatives, expected_final=spec["expected_final"],
                native_comparisons=[dict(field=k, actual=a, expected=b,
                                         agrees=json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True))
                                    for k, (a,b) in checks.items()],
                source_boundaries={"model_inference":"NOT_OBSERVED; RUN-13 captures the projected input",
                                   "external_sites":"NOT_OBSERVED; the scenario uses local synthetic sources"},
                disposition="INDEPENDENT_REVIEW_REQUIRED")


def main(inputs, pg, out):
    sys.path[:0] = [str(HERE), str(ROOT / "tests/system")]
    from permit_guard import start, finish
    from runtime import formal_case
    if digest(BUILD) != BUILD_SHA:
        raise ValueError("Unreviewed W12-T09 build")
    binding = start("W12-T09", build=BUILD)
    protocol_file = HERE / "retest-protocol.json"
    registered = binding["integration_build"]["retest_protocol"]["protocol"]
    if (ROOT / registered["path"]).resolve() != protocol_file or digest(protocol_file) != registered["sha256"]:
        raise ValueError("The current permit covers a different retest protocol")
    protocol = read(protocol_file)
    if (protocol["manifest_sha256"] != BUILD_SHA or (ROOT/protocol["driver_path"]).resolve() != Path(__file__).resolve()
            or digest(Path(__file__)) != protocol["driver_sha256"]):
        raise ValueError("The loaded CASE-05 collector differs from the reviewed protocol")
    for name, pin in protocol["support"].items():
        source = (ROOT / name).resolve()
        if not source.is_relative_to(HERE) or digest(source) != pin:
            raise ValueError("Changed CASE-05 protocol component")
    if inputs != (ROOT / ".runtime/verified").resolve():
        raise ValueError("Use the admitted project input directory")
    for name, pin in protocol["frozen_inputs"].items():
        source = (ROOT / name).resolve()
        if not source.is_relative_to(inputs) or digest(source) != pin:
            raise ValueError("Changed signed CASE-05 input")
    cards = inputs / "plan/tasks/session_cards.json"
    if digest(cards) != CARDS_SHA:
        raise ValueError("Frozen task packet changed")
    card, = (item for item in read(cards)["tasks"] if item["id"] == "W12-T09")
    spec = card["case_spec"]
    out.mkdir(parents=True, exist_ok=False)
    raw = out / "scenario"
    write(out / "expected.json", dict(build_sha256=BUILD_SHA, cards_sha256=CARDS_SHA, binding=binding,
                                      case_spec=spec, acceptance=card["acceptance"], fr_coverage=card["fr_coverage"]))
    try:
        formal_case(BUILD, inputs, pg, raw)
        finish("W12-T09", binding)
        # Run the independently reviewed ordinary-contract controls under the same permit.
        # They use their own synthetic merchandise and produce separate source witnesses.
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(HERE/"verify.py"),
                        str(BUILD), str(inputs), str(pg), str(out/"contract-controls")], check=True)
        end = finish("W12-T09", binding)
    except Exception as error:
        write(out / "interruption.json", dict(exception=type(error).__name__, message=str(error)))
        raise
    finally:
        report = compare(spec, raw)
        report["originals"] = {p.name:digest(p) for p in raw.glob("*") if p.is_file()}
        report["additional_contract_evidence"] = {p.name:digest(p) for p in (out/"contract-controls").glob("*") if p.is_file()}
        write(out / "comparison.json", report)
    write(out / "finish.json", end)
    if (len(report["native_comparisons"]) != 12 or not all(x["agrees"] for x in report["native_comparisons"])
            or any(r["status"] == "NOT_OBSERVED" for r in report["steps"] + report["negative_branches"])):
        raise ValueError("Missing or disagreeing CASE-05 evidence; see comparison.json")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Usage: retest.py <verified inputs> <pg bin> <new evidence directory>")
    main(*(Path(a).resolve() for a in sys.argv[1:]))
