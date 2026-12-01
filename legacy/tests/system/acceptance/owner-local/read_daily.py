"""Read the actual compiled dbt model against the retained synthetic build snapshots."""
from collections import defaultdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import duckdb


def read(folder):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    model, = [m for m in manifest["nodes"].values() if m["resource_type"] == "model"]
    source = json.loads((folder / "source.json").read_bytes())
    shapes = {"employee_dim": "employee_id varchar,team varchar,valid_from date,valid_until date",
              "work_fact": "work_id varchar,employee_id varchar,work_date date,work_mode varchar,units int",
              "time_fact": "time_id varchar,employee_id varchar,work_date date,work_mode varchar,hours double"}
    with TemporaryDirectory() as tmp, duckdb.connect(str(Path(tmp) / (folder.name + ".duckdb")),
                                                       config={"enable_external_access": False}) as db:
        db.execute("CREATE SCHEMA approved")
        for table, shape in shapes.items():
            db.execute("CREATE TABLE approved." + table + "(" + shape + ")")
            placeholders = ",".join("?" for _ in shape.split(","))
            db.executemany("INSERT INTO approved." + table + " VALUES (" + placeholders + ")", source[table])
        rows = db.execute(model["compiled_code"]).fetchall()
    daily = defaultdict(lambda: [0, 0.0])
    for _, day, team, units, hours in rows:
        if str(day)[:7] in ("2026-10", "2026-11") and day.day <= 20:
            cell = daily[str(day), team]
            cell[0] += int(units)
            cell[1] += float(hours)
    return [[day, team, *values] for (day, team), values in sorted(daily.items())]


if __name__ == "__main__":
    print(json.dumps(read(Path(sys.argv[1]))))
