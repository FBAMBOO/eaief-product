"""F0 experiment: admit observed component rows into a disposable SQLite ledger."""
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import sys


def collect(db, fixtures, observations, run, records):
    keys = {(case, seed, arm) for case in fixtures for seed in (42, 43) for arm in ("full", "project")}
    rejects = []
    with db:
        db.execute("begin immediate")
        accepted = {(case,seed,arm):ref for case,seed,arm,ref in db.execute(
            "select entity,seed,arm,observation from accepted where run=?", (run,))}
        def observed_row(ref):
            data = observations.get(ref)
            if not isinstance(data, bytes) or hashlib.sha256(data).hexdigest() != ref:
                return None
            return json.loads(data)
        seen = set()
        for row in records:
            key = row["case"], row["seed"], row["arm"]
            ref = row["observation"]
            observed = observed_row(ref)
            if row["namespace"] != "component":
                reason = "wrong_namespace"
            elif key not in keys or key in seen:
                reason = "extra_or_duplicate"
            elif (not observed or observed["status"] != "completed" or observed["wire"] != 1
                  or not isinstance(observed["raw_response"], dict)):
                reason = "missing_observation"
            elif (key != (observed["case"], observed["seed"], observed["arm"])
                  or row["output"] != str(observed["raw_response"].get("content", "")).strip()
                  or observed["output"] != row["output"]):
                reason = "content_or_key_mismatch"
            elif key in accepted and accepted[key] != ref:
                reason = "conflicting_receipt"
            else:
                reason = None
                if key not in accepted:
                    db.execute("insert into accepted values(?,?,?,?,?)", (run, *key, ref))
                    accepted[key] = ref
            seen.add(key)
            if reason:
                rejects.append(dict(key=key, reason=reason))
        counts = {"full":0, "project":0}
        verified = set()
        for (case,seed,arm), ref in accepted.items():
            observed = observed_row(ref)
            if not observed or (case,seed,arm)!=(observed["case"],observed["seed"],observed["arm"]):
                rejects.append(dict(key=(case,seed,arm),reason="receipt_unavailable_or_changed"))
                continue
            verified.add((case,seed,arm))
            counts[arm] += int(observed["output"] == fixtures[case])
        missing = sorted(keys - verified)
        return dict(run=run, denominator=len(keys), observed=len(verified), missing=missing, rejects=rejects,
                    score=None if missing or rejects else counts, confidence_interval=None,
                    ci_reason="Sealed component example; no registered business population or noninferiority margin.")


def trial(e2, e1, output):
    output.mkdir(parents=True, exist_ok=False)
    base = e2 / "context/evidence"
    fixtures = {r["case"]:r["gold"] for r in json.loads((base / "fixtures.json").read_bytes())}
    with gzip.open(base / "responses.jsonl.gz","rb") as src:
        observations = {hashlib.sha256(line).hexdigest():line for line in src}
    rows = [dict(namespace="component", observation=ref, **{k:r[k] for k in ("case","seed","arm","output")})
            for ref,line in observations.items() for r in [json.loads(line)]]
    root = rows[0]
    failed = json.dumps(dict(json.loads(observations[root["observation"]]), status="failed"),sort_keys=True).encode()
    failed_ref = hashlib.sha256(failed).hexdigest()
    observations[failed_ref] = failed
    variants = dict(complete=rows, empty=[], missing=rows[1:], duplicate=rows+[root],
                    failed=[dict(root, observation=failed_ref)]+rows[1:],
                    unobserved=[dict(root, observation="absent")]+rows[1:],
                    changed=[dict(root, output=root["output"]+"?")]+rows[1:],
                    wrong_namespace=[dict(root, namespace="formal")]+rows[1:])
    with closing(sqlite3.connect(output / "component.sqlite")) as db:
        db.execute("create table accepted(run,entity,seed,arm,observation,primary key(run,entity,seed,arm))")
        results = {name:collect(db, fixtures, observations, name, data) for name,data in variants.items()}
        results["partial"] = collect(db, fixtures, observations, "backfilled", rows[1:])
    with closing(sqlite3.connect(output / "component.sqlite")) as db:
        results["backfilled"] = collect(db, fixtures, observations, "backfilled", [root])
        results["retry"] = collect(db, fixtures, observations, "backfilled", rows)
        modified = dict(observations)
        del modified[root["observation"]]
        results["missing_prior_observation"] = collect(db, fixtures, modified, "backfilled", [])
        modified[root["observation"]] = failed
        results["changed_prior_observation"] = collect(db, fixtures, modified, "backfilled", [])
        receipts = db.execute("select * from accepted order by run,entity,seed,arm").fetchall()
    with (output / "receipts.jsonl").open("x", encoding="utf8") as out:
        for run,case,seed,arm,ref in receipts:
            out.write(json.dumps(dict(run=run,case=case,seed=seed,arm=arm,observation_sha256=ref))+"\n")
    formal = (e1 / "labs/evaluation/evidence/product_matrix/inventory.jsonl").read_bytes()
    digest = hashlib.sha256(formal).hexdigest()
    assert digest == "4b6991c11cef8b7cd26dc292f218a1b67148730a77ac176df515f9784200632a"
    inventory = [json.loads(l) for l in formal.splitlines()]
    assert len(inventory) == len({(r["task"],r["variant"],r["seed"]) for r in inventory}) == 1008
    assert all(r["status"]=="not_run" and r["prohibited_events"] is None and r["product_score"] is None for r in inventory)
    assert all(results[n]["score"]==({"full":31,"project":70} if n in ("complete","backfilled","retry") else None)
               for n in results)
    summary = dict(component=results, formal=dict(executed=0, cells=len(inventory), accepted_ac=0,
                   score=None, prohibited_events=None, sha256=digest))
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf8")


if __name__ == "__main__":
    trial(*(Path(s) for s in sys.argv[1:]))
