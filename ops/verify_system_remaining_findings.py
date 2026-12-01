"""Independent readback of the 018 scoped-task, recovery and publication findings."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, ref, checked, read, save, classify
from verify_system_gate_findings import database


def verify(group):
    scope = group == "scope"
    assert scope or group == "state"
    base = OUT.parent / "release-018" / ("F13" if scope else "findings-state-audit") / "run-001"
    reg, end = ref(base / "protocol.json"), ref(base / "execution.json")
    p, e = read(checked(reg)), read(checked(end))
    assert e["candidate"] == p["candidate"] and e["registration"] == reg
    assert p["registered_at"] <= e["started_at"] <= e["ended_at"]
    graph = {n["id"]: n for n in read(ROOT / "baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    nodes = {}
    if scope:
        assert e["code"] == 0
        dataset, runner = p["data"][0], p["runner"]
        raw = e["raw"] + p["data"] + [p["previous"], ref(OUT / "gate-cases-018.json")]
        waiver = read(checked(raw[-1]))
        assert waiver["run_binding"]["candidate"] == p["candidate"]
        assert all(waiver["nodes"][k]["status"] == "PASS" for k in ("W12-A06", "SYS-T-AC06-R"))
        b, s = read(base/"business.json"), read(base/"separation.json")
        assert b["execution_denial"]["status"] == s["child_denial"] == 403
        assert b["parent_after"] == b["parent_after_description"]
        assert (b["parent_after"]["stage"], b["parent_after"]["state"]) == ("blocked", "partial")
        assert s["final_source"] == b["after_description"] and s["source_effects"] == 0
        assert all(row in s["final_source"] for row in b["initial_effect"])
        assert s["child_tools"] == [] and s["descriptive"] != s["formal"]
        assert set(s["required"]) == {"CAP-04:G2:capacity", "CAP-04:G2:fairness"}
        assert all(b["parent"]["staffing_gate"]["results"][k]["status"] == "insufficient_evidence" for k in s["required"])
        assert json.loads(b["child"]["proposal"])["parent_task_ref"] == s["parent"]
        assert s["parent"]["revision"] == b["parent_after"]["revision"] and s["parent"]["id"] == b["initial"]["id"] != b["child"]["id"]
        data, description = b["child_data"], b["description"]
        unmet = max(0, data["baseline"]["demand"] - data["baseline"]["capacity"])
        assert description["initial_unmet"] == unmet and description["causal_claim"] == "unsupported"
        for option in data["options"]:
            cost, capacity = (option["units"] * option[k] for k in ("unit_cost", "unit_capacity"))
            assert description["options"][option["id"]] == dict(cost=cost, extra_capacity=capacity,
                remaining_unmet=max(0, unmet-capacity), feasible=cost <= data["budget"])
        classify(nodes, graph, "W12-F13", "PASS",
            "Same-build scoped waiver and its expiry were independently checked. The original staffing task retained two hard gaps. The linked descriptive child calculated two alternatives from input quantities and prices, carried no tools, and both execution requests were refused. Source digests and the parent revision survived unchanged.", ref(base/"business.json"))
    else:
        dataset, runner = reg, p["tools"][0]
        raw = list(e["groups"].values()) + p["previous"] + p["original_boundary"] + p["tools"]
        for name, pin in e["groups"].items():
            result = read(checked(pin))
            assert result["candidate"] == p["candidate"] and result["registration"] == reg and result["code"] == 0
            assert e["started_at"] <= result["started_at"] <= result["ended_at"] <= e["ended_at"]
            raw.extend(result["files"])
        for name, count in (("short", 46), ("budget", 54), ("reconcile", 41), ("draft", 29)):
            rows = read(base/name/"raw/checks.json")
            assert len(rows) == count and all(r.get("observed", r.get("actual")) == r["expected"] for r in rows)
        budget = base/"budget/raw/ledger.sqlite"
        assert dict((u,(c,h,s)) for u,c,h,s in database(budget, "select * from accounts")) == {
            "steps":(3,0,2), "tokens":(8,0,7), "external":(1,0,1)}
        assert database(budget, "select count(*) from reservations") == [(0,)]
        for db in ("short/raw/independent-effects.sqlite", "budget/raw/source.sqlite"):
            assert database(base/db, "select count(*) from effects") == [(1,)]
        assert dict(database(base/"reconcile/raw/journal.sqlite", "select state,count(*) from jobs group by state")) == {
            "verified":5, "denied":1, "unknown_effect":1}
        for name in ("knowledge-cases-018", "gate-findings-018-phase", "orders-018-recovery"):
            pin = ref(OUT/(name + ".json"))
            assert read(checked(pin))["run_binding"]["candidate"] == p["candidate"]
            raw.append(pin)
        classify(nodes, graph, "W12-F17", "PASS",
            "Reopened the worker, budget and source journals and checked 170 state-transition, draft and fault observations alongside the distinct knowledge and gate records. An unresolved effect remained unknown. Replay and fenced delivery left one effect, all reservations released and recorded balances reconciled.", e["groups"]["reconcile"])
        audit = base/"audit/raw"
        a = read(audit/"native.json")
        assert a["returned_on_storage_fault"] == "unavailable" and a["before"] == a["after_fault"]
        assert not a["before"]["effects"] and not a["before"]["audit"]
        assert a["after_repeat"] == a["restored"] and len(a["after_recovery"]["effects"]) == 1
        for name in ("source.sqlite", "restored.sqlite"):
            effects = database(audit/name, "select operation,target,request_sha256,approval_sha256,quantity from approval_effect")
            events = database(audit/name, "select operation,request_sha256,approval_sha256,outcome from approval_audit order by seq")
            assert list(map(list, effects)) == a["restored"]["effects"] and len(effects) == 1
            assert list(map(list, events)) == a["restored"]["audit"] and [r[-1] for r in events] == ["committed","already-committed"]
        classify(nodes, graph, "W12-F32", "PARTIAL",
            "Source transaction and restored database agree. An unavailable durable audit prevented delivery, one effect was committed after recovery and the replay appended only a duplicate receipt. Scoped draft and publication evidence exists. This candidate lacks demonstrated end-of-retention disposal of the restricted payload.", e["groups"]["audit"])
    for pin in raw:
        checked(pin)
    return save("remaining-findings-018-" + group, dict(revision=p["revision"],
        candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg, execution=end, recalculator=ref(Path(__file__).resolve()), nodes=nodes,
        run_binding=dict(candidate=p["candidate"], dataset=dataset, runner=runner, raw=raw,
            registered_at=p["registered_at"], started_at=e["started_at"], ended_at=e["ended_at"],
            window_sources=[reg,end], isolation="Candidate 018 isolated application and native source stores", data_origin="SYNTHETIC")))


if __name__ == "__main__":
    print(verify(sys.argv[1]))
