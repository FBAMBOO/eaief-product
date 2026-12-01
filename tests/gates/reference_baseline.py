"""Independently compare the candidate to the signed inventory and replay the original receipt digests."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import REV, RUN, content, fingerprint, old_scope


def audit():
    original = ROOT/".runtime/verified"
    governance = RUN/"governance"
    owner = json.loads((governance/"owner-direction.json").read_bytes())
    manifest = json.loads((REV/"manifest.json").read_bytes())
    assert manifest["candidate_sha256"] == fingerprint({k:manifest[k] for k in ("revision","previous","files")})
    for name, pin in manifest["files"].items():
        content(dict(path=name,sha256=pin),REV)
    assert (REV/"owner-message.txt").read_text(encoding="utf8").strip() == content(owner["source"]).decode()
    for name, pin in json.loads((REV/"source-pins.json").read_bytes()).items():
        assert sha256((original/name).read_bytes()).hexdigest() == pin
    for name, key in [("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip","plan_sha256"), ("EAIEF_F2_E3_zh.zip","release_sha256")]:
        pack = ROOT.parent/name
        assert sha256(pack.read_bytes()).hexdigest() == manifest["previous"][key]
        with ZipFile(pack) as archive:
            assert archive.testzip() is None
    for name,field in [("tasks/session_cards.json","tasks"),("dispatch/dag.json","nodes")]:
        earlier = {n["id"]:n for n in json.loads((original/"plan"/name).read_bytes())[field]}
        current = {n["id"]:n for n in json.loads((REV/name).read_bytes())[field]}
        assert len(current) == (160 if field=="tasks" else 588) and current.keys() == earlier.keys()
        for key,n in current.items():
            old = earlier[key]
            assert n["predecessor"]["sha256"] == fingerprint(old)
            assert n["deps"] == old["deps"]
            if n["revision_policy"] == "site_release":
                for attribute in ("acceptance","steps","role","detail"):
                    if attribute in old:
                        assert n[attribute] == old[attribute], (key,attribute)
    assert sum(len(n["deps"]) for n in current.values()) == 2463
    acceptance=json.loads((REV/"acceptance.json").read_bytes())
    assert [len(acceptance[k]) for k in ("system_cases","acceptance","scenarios","quality_metrics")] == [54,18,6,14]
    assert sum(len(s["steps"]) for s in acceptance["scenarios"]) == 126
    trace=json.loads((REV/"trace.json").read_bytes())
    for key,size in (("functional_requirements",80),("semantic_units",748),("pocs",14),("poc_exit_criteria",68),
                     ("adrs",14),("findings",32),("benchmark_tasks",24)):
        assert len({v["id"] for v in trace[key]}) == size
    proposal=json.loads((governance/"reuse-proposal.json").read_bytes())
    assert proposal["baseline"] == manifest["candidate_sha256"] and proposal["registry"] == owner["prior_registry"]
    states,records=old_scope(owner)
    assert set(proposal["rows"]) == {k for k,s in states.items() if s["status"]=="ACCEPTED"}
    for key,row in proposal["rows"].items():
        assert row["criterion_sha256"] == fingerprint(current[key]) and row["predecessor_receipt"] == states[key]["receipt_digest"]
        assert current[key]["revision_policy"] != "site_release"
        if key not in records:
            assert key in ("BOUND-A06-G","BOUND-A14-G")
            continue
        record=records[key]
        assert row["subject_sha256"] == record["subject_sha256"] and row["upstream_receipts"] == record["upstream_receipts"]
        assert record["evidence"].keys()==row["original_evidence"].keys()
        for role, orig in record["evidence"].items():
            pin=row["original_evidence"][role]
            assert pin["sha256"] == orig["sha256"] and pin["path"] == "evidence/admission/project-development/dispatch/"+orig["path"]
            content(pin)
        if current[key]["prior_evidence_mode"]=="REASSESS_REFERENCE":
            assert row["scope"]
            if current[key]["kind"] == "signature":
                authority=json.loads(content(row["original_evidence"]["authority"]))
                objects = {fingerprint(v):v for v in authority["object_manifest"]}
                assert set(objects)=={v["manifest_sha256"] for v in row["bound_objects"]}
                for item in row["bound_objects"]:
                    orig=objects[item["manifest_sha256"]]
                    assert all(item[k]==orig[k] for k in item.keys() & orig.keys())
            else:
                assert row["scope_authority"] and row["new_or_broader_candidate_requires_reassessment"]
    return dict(nodes=len(current), edges=2463, tasks=160, fr=80, semantic_units=748, system_cases=54,
                ac=18, scenario_steps=126, benchmark_keys=24*14*3, eligible_original_scopes=len(proposal["rows"]),
                carried_by_kind=dict(Counter(current[key]["kind"] for key in proposal["rows"])))


if __name__=="__main__":
    print(json.dumps(audit(),ensure_ascii=False))
