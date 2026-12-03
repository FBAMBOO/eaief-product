"""Recount the saved Q02 observations from their judgements, without querying a product store."""

import gzip
import itertools
import json
import sqlite3
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
EDITIONS = {"development": "q02-development", "s1": "s1-retrieval", "holdout": "q02-holdout"}
STORES = ("sqlite", "pg14", "pg19")
METHODS = ("lexical", "vector", "fused")
CUTOFFS = (1, 5, 10)


def read_archive(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def recount(rows, questions):
    with sqlite3.connect(":memory:") as db:
        db.executescript(
            "CREATE TABLE label (q, d, PRIMARY KEY (q, d));"
            "CREATE TABLE query (q, m, k, PRIMARY KEY (q, m, k));"
            "CREATE TABLE hit (q, m, k, d, PRIMARY KEY (q, m, k, d));"
        )
        db.executemany(
            "INSERT INTO label VALUES (?, ?)",
            ((q["id"], doc) for q in questions for doc in q["relevant"]),
        )
        assert {q["id"] for q in questions} == {q["id"] for q in rows}
        for row, method, k in itertools.product(rows, METHODS, CUTOFFS):
            key = f"{method}@{k}"
            ids = row["rankings"][key]
            assert len(ids) == len(row["scores"][key]) <= k
            db.execute("INSERT INTO query VALUES (?, ?, ?)", (row["id"], method, k))
            db.executemany(
                "INSERT INTO hit VALUES (?, ?, ?, ?)",
                ((row["id"], method, k, doc) for doc in ids),
            )
        db.execute("""
            CREATE TEMP TABLE counts AS
            SELECT q.q, q.m, q.k, count(h.d) AS returned, count(l.d) AS correct
            FROM query q LEFT JOIN hit h USING (q, m, k)
            LEFT JOIN label l ON (h.q, h.d) = (l.q, l.d)
            GROUP BY q.q, q.m, q.k
        """)
        metrics = {}
        for m, k, correct, requested, relevant, returned, shortfall in db.execute("""
            SELECT m, k, sum(correct), sum(k), (SELECT count(*) FROM label),
                   sum(returned), sum(k - returned)
            FROM counts GROUP BY m, k
        """):
            metrics[f"{m}@{k}"] = dict(
                relevant_returned=correct,
                requested=requested,
                relevant=relevant,
                returned=returned,
                shortfall=shortfall,
            )
        differences = {
            f"{q}@{k}": delta
            for q, k, delta in db.execute("""
                SELECT f.q, f.k, f.correct - l.correct
                FROM counts f JOIN counts l USING (q, k)
                WHERE f.m = 'fused' AND l.m = 'lexical' AND f.correct <> l.correct
            """)
        }
        return metrics, differences


def main():
    for line in (HERE / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest, name = line.split("  ", 1)
        assert sha256((HERE / name).read_bytes()).hexdigest() == digest, name
    record = json.loads((HERE / "verification.json").read_bytes())
    archive = REPO / "tests" / "retrieval"
    thresholds = json.loads((archive / "q02-thresholds.json").read_bytes())
    first = read_archive(archive / "q02-first.json.gz")
    stopped = []
    for edition, dataset in EDITIONS.items():
        data = REPO / "datasets" / dataset
        questions = json.loads((data / "judgements.json").read_bytes())["queries"]
        reference = read_archive(HERE / f"{edition}-sqlite.json.gz")["rows"]
        for store in STORES:
            observed = read_archive(HERE / f"{edition}-{store}.json.gz")
            for field in ("documents", "judgements"):
                assert (
                    observed[f"{field}_sha256"]
                    == sha256((data / f"{field}.json").read_bytes()).hexdigest()
                )
            assert observed["measured_commit"] == record["selected"]
            assert observed["fusion_tie"] == record["rule"]
            assert observed["rows"] == reference, (edition, store, "cross-store scores and order")
            metrics, deltas = recount(observed["rows"], questions)
            assert (
                metrics == observed["metrics"] == record["results"][f"{edition}-{store}"]["metrics"]
            )
            assert deltas == observed["hybrid_minus_lexical"]
            if edition == "s1":
                for row, old in zip(reference, first["rows"], strict=True):
                    assert row["id"] == old["id"]
                    assert all(
                        row["rankings"][f"lexical@{k}"] == old["rankings"][f"lexical@{k}"]
                        for k in CUTOFFS
                    )
            for k in CUTOFFS:
                fused = metrics[f"fused@{k}"]
                lexical = metrics[f"lexical@{k}"]
                reasons = []
                if edition == "s1":
                    floor = thresholds["hybrid_thresholds"][str(k)]
                    for ratio, denominator in (
                        ("precision_at_k", "requested"),
                        ("recall_at_k", "relevant"),
                    ):
                        n, d = floor[ratio]
                        if fused["relevant_returned"] * d < n * fused[denominator]:
                            reasons.append("frozen precision/recall")
                            break
                    if (
                        fused["returned"] < floor["returned"]
                        or fused["shortfall"] > floor["shortfall"]
                    ):
                        reasons.append("frozen returned/shortfall")
                if (
                    fused["relevant_returned"] < lexical["relevant_returned"]
                    or fused["returned"] < lexical["returned"]
                    or fused["shortfall"] > lexical["shortfall"]
                ):
                    reasons.append("lexical comparator")
                if reasons and edition in ("s1", "holdout"):
                    stopped.append([edition, store, k, reasons])
            print(
                edition,
                store,
                {m: [metrics[f"{m}@{k}"]["relevant_returned"] for k in CUTOFFS] for m in METHODS},
            )
    assert stopped == record["stop"]
    print("Ruling 40(e) stop conditions observed:", stopped)


if __name__ == "__main__":
    main()
