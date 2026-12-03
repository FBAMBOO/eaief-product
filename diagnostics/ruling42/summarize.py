"""Deliver empirical quantiles without replacing the raw rows, skipped calls or fault controls."""

import json
import sys
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median


def summary(rows):
    durations = sorted(row["commit_s"] for row in rows if row["commit_s"] is not None)
    result = dict(
        calls=len(rows),
        reached_commit=len(durations),
        outcomes=dict(Counter(row["outcome"] for row in rows)),
    )
    if durations:
        result.update(
            median_s=median(durations),
            p95_s=durations[ceil(0.95 * len(durations)) - 1],
            p99_s=durations[ceil(0.99 * len(durations)) - 1],
            max_s=max(durations),
        )
    result["over_one_second"] = [row for row in rows if (row["commit_s"] or 0) > 1]
    return result


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    rows = [
        json.loads(line)
        for line in (folder / "changes.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    data = {
        k: summary([r for r in rows if r["backend"] == k])
        for k in sorted({r["backend"] for r in rows})
    }
    print(json.dumps(data, indent=2))
    (folder / "summary.json").write_text(json.dumps(data), encoding="utf-8")
