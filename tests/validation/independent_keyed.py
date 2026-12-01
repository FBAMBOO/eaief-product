"""Independent controls using an alternate SQL statement over the frozen source facts."""
from contextlib import closing
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/validation"))
from validation_fixture import validation_fixture


def source_gold(inputs):
    spec = spec_from_file_location("original_pilot", inputs / "F11/input_v1/pilot/fixture.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    with closing(module.make_db()) as db:
        return [list(row) for row in db.execute("""
            WITH f(employee_id, day, numerator, denominator) AS (
              SELECT employee_id, work_date, units, 0.0 FROM work_fact WHERE work_mode='production'
              UNION ALL SELECT employee_id, work_date, 0, hours FROM time_fact WHERE work_mode='production')
            SELECT substr(f.day,1,7), d.team, sum(numerator), sum(denominator), sum(numerator)*1.0/sum(denominator)
            FROM f JOIN employee_dim d ON f.employee_id=d.employee_id AND f.day >= d.valid_from AND f.day < d.valid_until
            WHERE substr(day,1,7) IN ('2026-10','2026-11') AND substr(day,9,2)<='20'
            GROUP BY substr(day,1,7), d.team ORDER BY 1,2
        """)]


def main(inputs, pg, out):
    out.mkdir(parents=True, exist_ok=False)
    rows = source_gold(inputs)
    evidence = []
    with validation_fixture(inputs,pg,out/"state") as env:
        port = env["validator"]
        def observe(name, expected, **kwargs):
            subject, _, _ = env["register"](name, gold=rows, **kwargs)
            result = port.evaluate(subject)
            actual = result["validation"]["status"]
            evidence.append(dict(case=name,expected=expected,actual=actual,passed=actual==expected,
                                 reference=result["reference"],differences=result["differences"]))
            return result
        good = observe("permute_source_order","pass",artifact_rows=[rows[i] for i in (3,1,2,0)])
        shifted = deepcopy(rows)
        for i,sign in [(1,1),(3,-1)]:
            shifted[i][2] += 11*sign
            shifted[i][4] = shifted[i][2]/shifted[i][3]
        observe("same_total_displaced","fail",artifact_rows=shifted)
        observe("extra_duplicate","fail",artifact_rows=[*rows,rows[-1]])
        merged=deepcopy(rows[:-1])
        merged[-1][2]+=rows[-1][2]
        merged[-1][3]+=rows[-1][3]
        merged[-1][4]=merged[-1][2]/merged[-1][3]
        observe("drop_negative_group","fail",artifact_rows=merged)
        missing=deepcopy(rows)
        missing[-1][-1]=None
        observe("untyped_value","inconclusive",artifact_rows=missing)
        observe("stale_qualification","inconclusive",spec_change={"valid_until":env["clock"][0]})
        observe("cross_version","inconclusive",readback_change={"test_version":"SIM-other-build"})
        observe("self_review","inconclusive",spec_change={"producer":"independent-qa"})
        observe("no_execution","not_run",disposition="not_run",omit=["artifact","readback"])
        observe("unapproved_na","inconclusive",readback_change={"status":"not_applicable"})
        with closing(sqlite3.connect(env["registry_origin"])) as db,db:
            db.execute("DELETE FROM ref_reader WHERE tenant=? AND id=?",("site_east","permute_source_order"))
        try:
            port.reopen(good["reference"])
            denied = False
        except (ValueError, PermissionError):
            denied = True
        evidence.append(dict(case="post_reopen",actual=denied,expected=True,passed=denied))
        # The independent registry must distinguish key holders, beyond two nominally distinct labels.
        writer=env["keys"]["artifact-writer"]
        keys={k:writer.public_key().public_bytes_raw().hex() for k in env["keys"]}
        subject, _, readback=env["register"]("same-key-two-identities",gold=rows,spec_change={"public_keys":keys})
        env["put"]("readback",subject,readback,key=writer)
        response=port.evaluate(subject)["validation"]["status"]
        evidence.append(dict(case="same-key-two-identities",expected="inconclusive",actual=response,passed=response=="inconclusive"))
    (out/"controls.json").write_text(json.dumps(dict(independent_source_rows=rows,cases=evidence),indent=2),encoding="utf8")
    print(sum(v["passed"] for v in evidence),len(evidence))
    return int(not all(v["passed"] for v in evidence))


if __name__=="__main__":
    sys.exit(main(*(Path(p).resolve() for p in sys.argv[1:])))
