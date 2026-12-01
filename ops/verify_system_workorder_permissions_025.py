"""Join every ordinary authorization observation to the native work-order and effect tables."""
from contextlib import closing
import json
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT, BASE, read, ref, save


def verify():
    folder = BASE / "remediation-025/source-write-boundary"
    end = read(folder / "execution.json")
    plan = read(folder / "registration.json")
    assert end["registration"] == ref(folder / "registration.json")
    for pin in (plan["candidate"], plan["runner"], end["authority"], end["receiver"]):
        assert pin == ref(ROOT / pin["path"])
    assert plan["registered_at"] <= end["started_at"] <= end["ended_at"]
    observations = read(ROOT / end["receiver"]["path"])
    assert len({row["order"] for row in observations}) == len(observations) == 300
    p95 = {}
    with closing(sqlite3.connect((ROOT / end["authority"]["path"]).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        for phase in ["enabled", "withdrawn", "reenrolled"]:
            subset = [r for r in observations if r["phase"] == phase]
            assert {r["order"] for r in subset} == {f"{phase}-{i}" for i in range(100)}
            p95[phase] = sorted(r["elapsed_ns"] for r in subset)[94] / 1e6
            for r in subset:
                key = r["order"]
                source = db.execute("select team,revision from work_orders where tenant='demo' and id=?", (key,)).fetchone()
                effects = db.execute("select before_revision,after_revision,old_team,new_team,approver,executor from effects where order_id=?", (key,)).fetchall()
                if phase == "withdrawn":
                    assert source == ("B", 7) and not effects and r["observed"] == {"denied":"No active SIM work-order capability"}
                    assert r["readback"]["state"] != "verified"
                else:
                    assert source == ("A", 8) and effects == [(7,8,"B","A","sim-approver","sim-executor")]
                    assert r["readback"]["state"] == "verified"
        assert db.execute("select count(*) from effects").fetchone() == (200,)
    result = dict(candidate=plan["candidate"], registration=end["registration"], execution=ref(folder / "execution.json"),
                  recalculator=ref(Path(__file__).resolve()), actual_calls=300, successful_transfers=200, withdrawn_effects=0,
                  p95_ms=p95, met_local_target={k:v<=plan["local_target_ms"] for k,v in p95.items()},
                  audit_scope="Caller captured each refusal and its cause. Source physical effects and independent readbacks were reopened. All-channel policy audit is outside this measurement.")
    out = folder / "independent-review.json"
    if out.exists():
        assert read(out) == result
    else:
        save(out, result)
    return ref(out)


if __name__ == "__main__":
    print(json.dumps(verify()))
