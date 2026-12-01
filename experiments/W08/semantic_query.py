"""Run one registered, read-only SIM metric on a versioned local snapshot."""
import hashlib
import json
from pathlib import Path
from contextlib import closing
import sys
import tempfile


DEFINITION = {
    "metric": "productivity.v2", "months": ["2026-10", "2026-11"],
    "calendar": "source Gregorian day (timezone-free date)", "unit": "work units per production hour",
    "grain": "employee-day then calendar month and team", "dimension_matches": 1,
    "denominator": "production hours", "environment": "SIM-A",
    "source": "F11/input_v1/pilot", "test_version": "signed-p08+keyed-v1",
    "watermark": "0e8eaa12cdb2aa042af1a2573931c19c0768fc14f6f0f9290ecd8c075636c4b9",
}
PINS = {"E1/labs/integration/p08.py":"09a1eb847231939598dcd9fa64a69a8697566dd5fd2db545d4a41c38a637a36b",
        "F11/input_v1/pilot/query_sqlite.sql":"cbbc967e088a758e90f2bb73c2a433a9da160daebef37931ea11528a997674a4",
        "F11/input_v1/pilot/fixture.py":"5c0fa18c2c21107f4aee25a58b6dfdfc1e7d95f8efff11f0cb7f58219193a559"}


def digest(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def run(inputs, request, engine):
    for file, expected in PINS.items():
        if hashlib.sha256((inputs/file).read_bytes()).hexdigest() != expected:
            raise ValueError("Changed signed component: " + file)
    sys.path.insert(0, str(inputs/"E1/labs/integration"))
    import p08
    fields = set(DEFINITION) | {"cutoff", "role"}
    gaps = [k for k, v in DEFINITION.items() if request.get(k) != v or type(request.get(k)) is not type(v)]
    if set(request) != fields or gaps or engine not in ("sqlite", "duckdb"):
        return {"status":"gap", "missing_or_changed":sorted(set(gaps) | (fields ^ set(request))), "executed":0}
    typed = p08.Request(role=request["role"], cutoff=request["cutoff"])
    if not p08.permitted(typed):
        return {"status":"gap", "missing_or_changed":["authorization_or_period"], "executed":0}
    snapshot = p08.data(inputs/"F11")
    watermark = digest(snapshot)
    if watermark != request["watermark"]:
        return {"status":"gap", "missing_or_changed":["watermark"], "executed":0}
    template = (inputs/"F11/input_v1/pilot/query_sqlite.sql").read_text("utf8")
    with tempfile.TemporaryDirectory() as temp:
        with closing(p08.database(Path(temp)/"synthetic.db", engine, snapshot)) as db:
            rows = p08.execute_plan(db, typed, template, engine, "template")
    if rows != p08.oracle(snapshot, typed.cutoff):
        raise ValueError("Source-key reconciliation failed")
    return {"status":"ok", "executed":1, "rows":rows, "watermark":watermark,
            "test_version":DEFINITION["test_version"], "columns":["month", "team", "units", "hours", "rate"]}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("request", type=Path)
    parser.add_argument("engine", choices=["sqlite","duckdb"])
    args = parser.parse_args()
    print(json.dumps(run(args.inputs.resolve(), json.loads(args.request.read_bytes()), args.engine)))
