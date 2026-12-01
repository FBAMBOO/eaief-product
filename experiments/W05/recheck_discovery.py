"""Replay the disclosed panel, signed baselines and explicit provenance controls."""
import argparse
import json
from pathlib import Path

from discovery import discover_rounds
from run import ROOT, load, save, sha, verify


def main(inputs, out):
    base = ROOT / "evidence/X-SCOPE-W05-T03"
    old = base / "attempt-001"
    panel = base / "independent-panel-001/unsealed-cases.json"
    paths = ["E2/reasoning/candidate.py", "E2/review/reasoning/inputs.json",
             "E2/review/reasoning/gold.json", "E3/governance/G1/mixed.json"]
    pins = verify(inputs, paths)
    discover = load("pinned_discovery", inputs / paths[0]).discover
    checks = []

    def check(name, expected, actual):
        checks.append(dict(case=name, expected=expected, actual=actual, passed=actual == expected))

    cases = json.loads((inputs / paths[1]).read_bytes())
    refs = {r["key"]: r for r in json.loads((inputs / paths[2]).read_bytes())}
    signed = []
    for c in cases:
        r = discover_rounds(discover, c["action"], c["jurisdiction"], c["rules"][:1], c["rules"][1:],
                            c["facts"], c["catalog"])
        expected = {k: refs[c["key"]][k] for k in r["final"]}
        check(c["key"], expected, r["final"])
        signed.append(dict(key=c["key"], observed=r))
    for n, c in enumerate(json.loads((inputs / paths[3]).read_bytes())["cases"]):
        r = discover_rounds(discover, "issue", "s", c["rules"][:1], c["rules"][1:], c["facts"], [])
        check(f"signed-mixed-{n}", c["expected"], {k: r["final"][k] for k in c["expected"]})
        signed.append(dict(key=f"mixed-{n}", observed=r))

    def rule(terms):
        return {"action": "inspect", "jurisdiction": "lab", "requires": terms}

    def fact(name, status, root=None, predicate="p"):
        return dict(id=name, predicate=predicate, status=status, source_root=root)

    exposed = []
    for n, case in enumerate(json.loads(panel.read_bytes())):
        facts = []
        for term, value in case["known"].items():
            states = ["true", "false"] if value == "conflict" else [
                "unknown" if value is None else str(value).lower()]
            for state in states:
                facts.append(fact(f"{n}-{term}-{state}", state, predicate=term))
        r = discover_rounds(discover, "inspect", "lab", [rule(case["first"])],
                            [rule(case["after"])], facts, [])
        check(f"exposed-{n}-first", sorted(case["first"]), r["first"]["required"])
        check(f"exposed-{n}-final", sorted(case["first"] + case["after"]), r["final"]["required"])
        check(f"exposed-{n}-class", case["decision"], r["diagnostics"]["final"]["classification"])
        exposed.append(dict(scenario=case["scenario"], observed=r))

    true = fact("a", "true", "source-1")
    false = fact("b", "false", "source-2")
    alias = {"alias": "p-alias", "canonical": "p", "signed": True}
    controls = [
        ("separate", [true, false], [], "conflict", True),
        ("same-root", [true, false | {"source_root": "source-1"}], [], "conflict", False),
        ("unknown-root", [true, false | {"source_root": None}], [], "conflict", False),
        ("duplicate", [true, true, fact("c", "unknown")], [], "established", None),
        ("different-predicate", [true, false | {"predicate": "q"}], [], "established", None),
        ("signed-alias", [true, false | {"predicate": "p-alias"}], [alias], "conflict", True),
        ("unsigned-alias", [true, false | {"predicate": "p-alias"}],
         [alias | {"signed": False}], "established", None),
        ("ambiguous-alias", [true, false | {"predicate": "p-alias"}],
         [alias, alias | {"canonical": "q"}], "established", None),
    ]
    for name, facts, catalog, classification, distinct in controls:
        r = discover_rounds(discover, "inspect", "lab", [rule(["p"])], [], facts, catalog)
        diagnosis = r["diagnostics"]["final"]
        check(name + "/classification", classification, diagnosis["classification"])
        check(name + "/roots", distinct, diagnosis["conflicts"][0]["distinct_declared_roots"]
              if diagnosis["conflicts"] else None)
        if distinct is not None:
            ids = [entry["fact_id"] for side in ("true", "false")
                   for entry in diagnosis["conflicts"][0]["evidence"][side]]
            check(name + "/opposing-receipts", ["a", "b"], ids)

    out.mkdir(parents=True, exist_ok=False)
    source = Path(__file__).parent
    subject = dict(node="X-SCOPE-W05-T03", operation="bounded F0 discovery and evidence conflict diagnosis",
                   previous_subject=sha((old / "subject.json").read_bytes()),
                   components={"experiments/W05/" + n: sha((source / n).read_bytes()) for n in
                               ("obligations.py", "discovery.py", "run.py", "recheck_discovery.py")})
    save(out / "subject.json", subject)
    save(out / "checks.json", checks)
    save(out / "signed-observations.json", signed)
    save(out / "disclosed-regressions.json", exposed)
    failed = [r["case"] for r in checks if not r["passed"]]
    save(out / "manifest.json", dict(frozen=pins, disclosed_panel_sha256=sha(panel.read_bytes()),
         signed_rows=len(signed), disclosed_regressions=len(exposed), controls=len(controls), checks=len(checks),
         failures=failed, formal_acceptance=False, business_gold=None, business_threshold=None,
         evidence={p.name:sha(p.read_bytes()) for p in out.iterdir()}))
    print("W05-T03", len(checks), failed, sha((out / "subject.json").read_bytes()))
    return bool(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raise SystemExit(main(args.inputs, args.output))
