"""Validate the exported source and run the portable synthetic suites."""
import ast
import csv
from graphlib import TopologicalSorter
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SUITES = (
    "tests/context/claim_delivery_checks.py",
    "tests/catalog/derivation_roots.py",
    "tests/admission/test_final_confirmation_return.py",
)
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def check_source():
    paths = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"])
    files = [ROOT / path.decode("utf-8") for path in paths.split(b"\0") if path]
    if not files:
        raise SystemExit("The checkout contains no tracked files.")
    counts = {"Python": 0, "JSON": 0}
    for path in files:
        text = path.read_text(encoding="utf-8-sig")
        if HAN.search(str(path.relative_to(ROOT))) or HAN.search(text):
            raise SystemExit(f"Untranslated text in {path.relative_to(ROOT)}")
        if HAN.search(unescape(text)):
            raise SystemExit(f"Untranslated HTML entity in {path.relative_to(ROOT)}")
        if path.suffix == ".py":
            ast.parse(text, filename=str(path))
            counts["Python"] += 1
        elif path.suffix == ".json":
            json.loads(text)
            counts["JSON"] += 1
    print(f"Checked {len(files)} text files, {counts['Python']} Python modules and {counts['JSON']} JSON files.", flush=True)


def check_planning():
    release = ROOT / "baseline-revisions/CR-F2-005"
    def read(part):
        return json.loads((release / part).read_bytes())
    cards = read("tasks/session_cards.json")["tasks"]
    nodes = read("dispatch/dag.json")["nodes"]
    ids = {row["id"] for row in nodes}
    if len(cards) != len({r["id"] for r in cards}) or len(cards) != 160 or len(ids) != len(nodes) or len(ids) != 588:
        raise ValueError("Task or dependency graph inventory differs from the engineering specification.")
    graph = {row["id"]: row["deps"] for row in nodes}
    if any(dep not in ids for deps in graph.values() for dep in deps):
        raise ValueError("The graph contains a reference to a missing dependency.")
    tuple(TopologicalSorter(graph).static_order())
    for revision in ("CR-F2-004", "CR-F2-005"):
        registry = json.loads((ROOT / "baseline-revisions" / revision / "gates/scope_registry.json").read_bytes())
        pending = registry["pending_english_revalidation"]
        if registry["effective"] or len(pending) != 2 or any(s["status"] != "PENDING_ENGLISH_REVALIDATION" or s["subject_sha256"] or s["approval"] or s["independent"] for s in pending):
            raise ValueError("The English checkout must start without inherited signature-bound grants.")
    acceptance = read("acceptance.json")
    if len(acceptance["acceptance"]) != 18 or any(x["accepted"] is not False for x in acceptance["acceptance"]):
        raise ValueError("The English edition must have 18 unaccepted criteria.")
    if len(acceptance["system_cases"]) != 54 or any(x["system_status"] != "not_run" or x["actual"] is not None for x in acceptance["system_cases"]):
        raise ValueError("Expected 54 unexecuted English system cases.")
    if len(acceptance["scenarios"]) != 6 or any(x["status"] != "design_simulation_spec_not_run" for x in acceptance["scenarios"]):
        raise ValueError("Expected six unexecuted English scenarios.")
    print("Validated 160 task cards, 588 DAG nodes, 18 acceptance criteria, 54 system cases and six scenarios.", flush=True)
    source = ROOT / "reference-inputs/F11"
    lines = (source / "input_v1/baseline/EAIEF_Research_Requirements_v1.0_en.md").read_text(encoding="utf-8-sig").splitlines()
    trace = read("trace.json")
    for table, collection in (("semantic_obligations.tsv","semantic_units"),("product_fr_review.tsv","functional_requirements")):
        with (source / "review" / table).open(encoding="utf-8-sig", newline="") as stream:
            records = list(csv.DictReader(stream,delimiter="\t"))
        if [r["id"] for r in records] != [r["id"] for r in trace[collection]]:
            raise ValueError(f"Requirements trace does not match {table}.")
        if collection == "semantic_units" and any(not lines[int(r["source_line"])-1].strip() or not r["clause"].strip() for r in records):
            raise ValueError("A semantic obligation lacks its source text.")
    print("Verified the requirements trace for 748 semantic units and 80 functional requirements.", flush=True)


def check_parser_inputs():
    base = ROOT / "reference-inputs/E3/p05"
    root_digest = "3432a4802292b5d18467df407d20ae83376b61808ca25d42485a9716c6c7b0d0"
    if sha256((base / "candidate-pin-v8.json").read_bytes()).hexdigest() != root_digest:
        raise ValueError("The reference parser manifest differs from the registered source version.")
    pins = ["candidate-pin-v8.json"]
    checked = set()
    while pins:
        pin = pins.pop()
        for name, digest in json.loads((base / pin).read_bytes())["files_sha256"].items():
            if name in checked:
                continue
            path = (base / name).resolve()
            if not path.is_relative_to(base) or sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Invalid reference parser input: {name}")
            checked.add(name)
            if "candidate-pin" in name:
                pins.append(name)
    print(f"Verified {len(checked)} inputs in the reference parser dependency chain.", flush=True)


if __name__ == "__main__":
    check_source()
    check_planning()
    check_parser_inputs()
    for suite in SUITES:
        print(f"Running {suite}", flush=True)
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / suite)], cwd=ROOT, check=True)
    for folder, pattern in (("input_v1/pilot", "test_reference.py"), ("f1/p01", "test_*.py")):
        start = ROOT / "reference-inputs/F11" / folder
        print(f"Running synthetic reference checks from {folder}", flush=True)
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-m", "unittest", "discover",
                        "-s", str(start), "-p", pattern], cwd=ROOT, check=True)
