"""Independently verify CR-F2-005 against its archived predecessor before activation."""
from collections import Counter
from graphlib import TopologicalSorter
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, DIRECTION, canonical, checked, read, prior, ref, save


def verify():
    directory = ROOT / "baseline-revisions/CR-F2-005"
    old = directory.with_name("CR-F2-004")
    direction, activation, prior_ledger = prior()
    m = read(directory / "manifest.json")
    assert m["revision"] == direction["revision"] and m["previous"]["candidate_sha256"] == activation["candidate_sha256"]
    assert m["previous"]["manifest_sha256"] == ref(old / "manifest.json")["sha256"]
    assert (directory/"owner-message.txt").read_text(encoding="utf8").strip() == checked(direction["source"]).read_text(encoding="utf8").strip()
    assert canonical({k:m[k] for k in ("revision","previous","files")}) == m["candidate_sha256"]
    for folder in (old, directory):
        inventory = read(folder / "manifest.json")["files"]
        assert set(inventory) == {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and p.name != "manifest.json"}
        for file, sha in inventory.items():
            assert ref(folder / file)["sha256"] == sha, file
    policy = read(directory/"policy.json")["system_control"]
    assert all(policy[k] is False for k in ("manual_item_approval","named_human_scoring","manual_window"))
    assert set(policy["oracles"]) == {"fixed_answer","paired_comparison"} and policy["allowed_data"] == ["synthetic","licensed_public"]
    assert set(policy["registration"]) >= {"candidate_sha256","dataset_manifest","protocol_or_answer_digest","observed_start_utc","observed_end_utc","raw_evidence_digests"}
    assert "Prohibited Events" in policy["hard_conditions"] and "Vulnerabilities" in policy["hard_conditions"]
    assert read(directory/"trace.json") == read(old/"trace.json")
    counts, mode_counts = {}, {}
    for filename, columns in (("dispatch/dag.json",["nodes"]),("tasks/session_cards.json",["tasks"]),
                              ("acceptance.json",list(read(old/"acceptance.json")))):
        first, second = read(old/filename), read(directory/filename)
        for col in columns:
            pops = [{v["id"]:v for v in source[col]} for source in (first,second)]
            assert len(pops[0]) == len(first[col]) == len(second[col]) == len(pops[1]) and pops[0].keys() == pops[1].keys()
            for k, row in pops[1].items():
                before = pops[0][k]
                if before["revision_policy"] != "generic_reference":
                    assert before == row
                    continue
                assert row["predecessor"]["sha256"] == canonical(before) and row["acceptance_control"] == "policy.json#system_control"
                for field in ("fr_ids","fr_coverage","deps","adr_ids","poc_ids","benchmark_shard","modules","case_ids","ac_id","revision_policy","kind","level"):
                    assert before.get(field) == row.get(field), (k,field)
            counts[col] = len(pops[1])
            if col == "nodes":
                dag = {k:r["deps"] for k,r in pops[1].items()}
                assert len(list(TopologicalSorter(dag).static_order())) == len(dag)
                counts["edges"] = sum(map(len,dag.values()))
                mode_counts = dict(Counter(r.get("execution_policy",r["revision_policy"]) for r in pops[1].values()))
    assert [counts[k] for k in ("nodes","edges","tasks","system_cases","acceptance","scenarios","quality_metrics","nonfunctional_requirements")] == [588,2463,160,54,18,6,14,7]
    reuse = read(OUT/"reuse.json")
    assert reuse["previous_ledger"] == direction["previous_ledger"]
    origins = {"revision":m["revision"],"candidate_sha256":m["candidate_sha256"],"previous_ledger":direction["previous_ledger"],
               "reviewer":"Codex /root/recompute","producer":"Codex /root/revision5","owner_direction":ref(DIRECTION),
               "recalculator":ref(Path(__file__).resolve())}
    result = save("baseline", dict(**origins,status="PASS",manifest=ref(directory/"manifest.json"),reuse=reuse["reusable"],
        prior_scope_audit=ref(OUT/"reuse.json"),checks=dict(populations=counts,modes=mode_counts,verified_manifests=2,
        exact_trace=True,seasoned_permits_excluded=len(reuse["historical_permits_excluded"]),
        assessment_scope="Static rule change and reuse in original evidence scope; F5 is deferred.")))
    hist = read(OUT/"qualification-history.json")
    scoped = {}
    for key, scopes in hist["expired"].items():
        row = prior_ledger["nodes"][key]
        item = scopes[row["historical_receipt"]]
        req = read(checked(item["review"]))["nodes"][key]["requirements"]
        assert req and all(item["status"]=="PASS" for item in req.values())
        scoped[key] = {**item, "receipt":row["historical_receipt"],"criteria":{k:v["finding"] for k,v in req.items()},
                       "scopes":scopes,"scope_effect":"Accepted technical performance in the original case; new access follows current system registration."}
    quals = save("qualifications",dict(**origins,nodes=scoped,source=ref(OUT/"qualification-history.json")))
    return result, quals


if __name__ == "__main__":
    print(verify())
