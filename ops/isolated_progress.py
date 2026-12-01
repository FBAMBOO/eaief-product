"""Bind the isolated observations to the frozen card, FR and semantic inventories."""
import argparse
import csv
import json
from collections import Counter
from functools import lru_cache
from graphlib import TopologicalSorter
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / ".runtime/verified/plan"
DISPATCH = ROOT / "evidence/admission/project-development/dispatch"
BASE = ROOT / "evidence/isolated-development/20261130"


def read(path):
    return json.loads(path.read_bytes())


def tab(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


@lru_cache(maxsize=None)
def artifact(path):
    path = path.resolve()
    name = path.relative_to(ROOT).as_posix()
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return {"path": name, "sha256": h.hexdigest()}


def verified(path, ref):
    found = artifact(path / ref["path"])
    if found["sha256"] != ref["sha256"]:
        raise ValueError("Registered bytes differ: " + found["path"])
    return found


def table_view(rows):
    from io import StringIO
    out = StringIO(newline="")
    fields = ("card", "title", "archive_status", "project_status", "technical_work", "evidence_groups", "receipt_paths", "evidence_selectors", "project_waiting_on", "external_requirements")
    writer = csv.DictWriter(out, fieldnames=fields, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: " | ".join(row[k]) if isinstance(row[k], list) else row[k] for k in fields})
    return out.getvalue().encode("utf-8-sig")


def technical_queue(config, prior_groups=None):
    """Recalculate affected local work without changing the signed project queue."""
    expected = prior_groups or {}
    graph = config["technical_dependencies"]
    groups = config["artifacts"]
    assert set(graph) <= groups.keys()
    assert all(set(parents) <= groups.keys() for parents in graph.values())
    order = TopologicalSorter({k:graph.get(k, []) for k in groups}).static_order()
    result = {}
    for key in order:
        paths = [ROOT / p for p in groups[key]]
        missing = [p.relative_to(ROOT).as_posix() for p in paths if not p.is_file()]
        upstream = [g for g in graph.get(key,[]) if result[g]["state"]!="OBSERVED"]
        changed = sorted(p["path"] for p in expected.get(key,[]) if (ROOT/p["path"]).is_file()
                         and artifact(ROOT/p["path"])["sha256"]!=p["sha256"])
        if expected:
            old_paths={v["path"] for v in expected.get(key,[])}
            changed=sorted(set(changed) | (old_paths ^ set(groups[key])))
        if upstream:
            state = "WAIT_UPSTREAM"
        elif missing:
            state = "READY_TO_PRODUCE"
        elif changed:
            state = "READY_TO_REVIEW_CHANGED_BYTES"
        else:
            state = "OBSERVED"
        result[key] = dict(state=state, dependencies=graph.get(key,[]), missing=missing, changed=changed, waiting_on=upstream)
    return result


def build():
    config = read(BASE / "bindings.json")
    ptr = read(DISPATCH / "current.json")
    receipts = {k: verified(DISPATCH, ptr[k]) for k in ("registry", "dispatch", "blockers")}
    registry = read(ROOT / receipts["registry"]["path"])
    dispatch = read(ROOT / receipts["dispatch"]["path"])
    blockers = {r["node_id"]: r for r in read(ROOT / receipts["blockers"]["path"])["nodes"]}
    cards = read(PLAN / "tasks/session_cards.json")["tasks"]
    dag_file = PLAN / "dispatch/dag.json"
    dag = {n["id"]: n for n in read(dag_file)["nodes"]}
    assert artifact(dag_file)["sha256"] == registry["dag_sha256"]
    formal = {r["node"]: r for r in tab(ROOT / "evidence/dispatch/tasks.tsv")}
    groups = {name: [artifact(ROOT / p) for p in paths] for name, paths in config["artifacts"].items()}
    outcomes = read(ROOT / config["acceptance_index"])
    matrix = read(BASE / "matrix-concise/independent-readback.json")
    findings = {v["card"]: v for v in read(BASE / "findings/readback.json")["findings"]}
    ac_cases = {v["id"]: v for v in outcomes["rows"]}
    assert len(ac_cases) == 54
    rows = []
    for card in cards:
        cid = card["id"]
        frozen = dag[cid]
        project = formal[cid]
        receipt = registry["records"].get(cid)
        status = project["project_development_status"]
        evidence = []
        if receipt:
            assert status == receipt["status"] and receipt["node_id"] == cid
            for role, ref in receipt["evidence"].items():
                evidence.append(dict(role=role, **verified(DISPATCH, ref)))
        setting = config["cards"].get(cid, {})
        group_names = list(setting.get("groups", []))
        work = setting.get("work", "Internal development evidence and independent opinion documented verified")
        missing = list(setting.get("external", []))
        selectors = []
        suffix = cid.rsplit("-", 1)[1]
        if cid.startswith("W12-A"):
            tests = ["T-AC" + suffix[1:] + "-" + k for k in ("P", "N", "R")]
            for key in tests:
                selectors.append(key + " = " + ac_cases[key]["status"])
            group_names.append("AC")
            work = "Sets the original three-system example for actual testing, original readback and the remaining boundary"
            if not missing:
                missing.append("Operational determination and eventual adoption of the original use of this card, the designated source and the trial construction")
        elif cid in findings:
            item = findings[cid]
            group_names.append("FND")
            linked_cases = [d[4:] for d in frozen["deps"] if d.startswith("SYS-")]
            selectors.append(item["finding"] + " / " + item["source_card"] + " / " + str(len(item["selected_controls"])) + "Original Contrast")
            for key in linked_cases:
                selectors.append(key + " = " + ac_cases[key]["status"])
            if linked_cases:
                group_names.append("AC")
            work = "Line by line Recalculation Archiving observation and use of examples from the current round of systems to verify"
            missing += [item["scope"], "By independent evaluation, check all the conditions and close them."]
        elif cid.startswith("W12-B"):
            shard = matrix["shards"][cid]
            group_names += ["matrix", "matrix_review"]
            selectors.append(shard["task_id"] + "/ 14 configurations x 3 seeds x 2 rounds")
            work = "Run local recommended models on a case-by-case basis and recalculate requests, responses, quantities used and reasons for termination"
            missing.append("Q06 Loss margin and cost calibration for formal product operation, stand-alone business standard answers, independently rated by two auditors")
        if not (evidence or group_names):
            raise ValueError("Technical evidence missing for " + cid)
        for group in dict.fromkeys(group_names):
            if group not in groups or not groups[group]:
                raise ValueError("Empty group " + group)
        rows.append(dict(card=cid, title=card["title"], archive_status=project["formal_at_basis"], project_status=status, project_deps=frozen["deps"],
                         project_waiting_on=blockers.get(cid, {}).get("waiting_on", []),
                         project_frontier=blockers.get(cid, {}).get("unresolved_frontier", []),
                         technical_work=work, evidence_groups=list(dict.fromkeys(group_names)),
                         registry_evidence=evidence, receipt_paths=[e["path"] for e in evidence], evidence_selectors=selectors, external_requirements=missing,
                         original_acceptance=card["acceptance"], fr=card["fr_ids"]))
    ids = {r["card"] for r in rows}
    assert len(rows) == len(ids) == 160 and set(config["cards"]) <= ids
    assert all(r["project_status"] == "ACCEPTED" or r["external_requirements"] for r in rows)
    fr = [{"fr": r["FR"], "criterion": r["Specialized acceptance certificate"], "source": r["Original artifact"], "implementation": r["main implementation card"],
           "tests": r["related system testing"].split()} for r in tab(PLAN / "trace/80-functional-requirements-implementation-and-acceptance.tsv")]
    semantic = [{"id": r["semantic unit"], "source": r["Original source"], "criterion": r["answer key"],
                 "cards": r["system acceptance work card"].split(), "design_cards": r["design audit task"].split(),
                 "oracle_source": r["verify source"], "obligation_type":r["Type"], "tests": r["sign-off system test cases"].split()}
                for r in tab(PLAN / "trace/source-requirements-and-semantic-matrix.tsv")]
    assert len(fr) == 80 and len(semantic) == 748
    for item in fr + semantic:
        assert set(item["tests"]) <= ac_cases.keys()
        assert set(item.get("cards", [item.get("implementation")])) <= ids
        assert set(item.get("design_cards", [])) <= ids
    return dict(scope="2026-11-30 Local synthesis development and technology review", project_inputs=receipts,
                cards_source=artifact(PLAN / "tasks/session_cards.json"), dag=artifact(dag_file),
                input_pins=[artifact(p) for p in (BASE/"bindings.json",ROOT/"evidence/dispatch/tasks.tsv",
                    PLAN/"gates/human_decisions.json",PLAN/"trace/80-functional-requirements-implementation-and-acceptance.tsv",PLAN/"trace/source-requirements-and-semantic-matrix.tsv",PLAN/"trace/links.tsv")],
                evidence_groups=groups, isolated_queue=technical_queue(config),
                scoped_case_exceptions=[{"id":c["id"],"residual":c["residual"],"status":c["status"]} for c in ac_cases.values() if c["residual"]],
                project_ready=dispatch["ready"],
                archive_card_counts=dict(Counter(r["archive_status"] for r in rows)),
                project_card_counts=dict(Counter(r["project_status"] for r in rows)),
                requirements=config["environment_requirements"], owner_questions=read(PLAN / "gates/human_decisions.json")["decisions"],
                cards=rows, fr=fr, semantic=semantic)


def publish_outputs(base, outputs, *, refresh, verify):
    """Keep byte-preserved old ledgers. A rerun repairs a stale TSV derived from the canonical JSON."""
    for filename, body in outputs.items():
        path = base / filename
        if path.is_file():
            old = path.read_bytes()
            if old == body:
                continue
            if verify or not refresh:
                raise ValueError("Ledger differs: " + filename)
            history = base / "history" / sha256(old).hexdigest()
            history.mkdir(parents=True, exist_ok=True)
            previous = history / filename
            if previous.exists():
                if previous.read_bytes() != old:
                    raise ValueError("History digest mismatch: " + filename)
            else:
                with previous.open("xb") as fp:
                    fp.write(old)
        elif verify:
            raise FileNotFoundError(path)
        with NamedTemporaryFile(dir=base, delete=False) as fp:
            fp.write(body)
            staged = Path(fp.name)
        try:
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--verify", action="store_true")
    modes.add_argument("--refresh", action="store_true", help="Archive and regenerate changed technical ledger outputs")
    modes.add_argument("--queue", action="store_true", help="Inspect any missing or changed isolated evidence and its dependents")
    parser.add_argument("--historical", action="store_true", help="Inspect the predecessor's isolated evidence groups")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT/"ops"))
    from reference_dispatch import active, run as reference_run
    if not args.historical and active():
        reference_run(refresh=args.refresh, queue=args.queue)
        raise SystemExit(0)
    if args.queue:
        path = BASE / "ledger.json"
        known = read(path)["evidence_groups"] if path.is_file() else {}
        queue = technical_queue(read(BASE/"bindings.json"), known)
        ready = {g:o for g,o in queue.items() if o["state"]!="OBSERVED"}
        print(json.dumps(dict(observed=len(queue)-len(ready),actions=ready), ensure_ascii=False,indent=2))
        raise SystemExit(0)
    sys.path.insert(0, str(ROOT/"ops"))
    from project_scope_registration import case_writer
    with case_writer(BASE):
        ledger = build()
        outputs = {"ledger.json": (json.dumps(ledger, ensure_ascii=False, indent=2) + "\n").encode(),
                   "tasks.tsv": table_view(ledger["cards"])}
        publish_outputs(BASE, outputs, refresh=args.refresh, verify=args.verify)
    print(json.dumps(dict(cards=len(ledger["cards"]), fr=len(ledger["fr"]), semantic=len(ledger["semantic"]),
                          project_counts=ledger["project_card_counts"], project_ready=ledger["project_ready"]), ensure_ascii=False))
