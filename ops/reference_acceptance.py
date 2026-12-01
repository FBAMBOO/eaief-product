"""Join revised acceptance objects to scoped observations and live DAG receipts."""
from collections import Counter
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from reference_dispatch import ROOT, RUN, REV, QUEUE, atomic, content, decode, encoded, fingerprint, read, ref


def build():
    source = ref(REV / "acceptance.json")
    specification = read(source)
    pointer = decode((QUEUE/"current.json").read_bytes())
    ledger = read(pointer["ledger"])
    historic = ref(ROOT/"evidence/synthetic-acceptance/20261130/ac-matrix-003.json")
    previous = {r["id"]:r for r in read(historic)["rows"]}
    followup = ref(ROOT/"evidence/isolated-development/20261130/owner-local-cases-review-001/review.json")
    peer = read(followup)
    technical = decode((ROOT/"evidence/isolated-development/20261130/ledger.json").read_bytes())
    rows = {}
    for obj in specification["system_cases"]:
        key = obj["id"]
        old = previous[key]
        status = ledger["nodes"]["SYS-" + key]
        evidence = [{k:s[k] for k in ("path","sha256")} for s in old["sources"]]
        for entry in evidence:
            content(entry)
        state = "SCOPED_OBSERVATIONS"
        finding = "The complete product must verify the current candidate, original assertion and independent review."
        if key in peer["system_cases"]:
            evidence.append(followup)
            finding = "Key-by-key comparison of source data, actual construction, output or writing records. Full candidate acceptance is recorded by the corresponding node."
            if key == "T-AC09-P":
                path = RUN/"pilot-independent-review-003/review.json"
                if path.is_file():
                    evidence.append(ref(path))
                    finding = "The 004 reference pilot verified the manager/ date/ source, working hours, volume of processing and differences, with an independent session against the standard ex ante answer."
        elif old["status"] == "PARTIAL_LOCAL_EVIDENCE":
            state = "PARTIAL"
            finding = "The remaining security claims require qualified independent security assessors to submit controlled coverage records."
        if status.get("subject"):
            evidence.extend([status["subject"],status["review"]])
        rows[key] = {"ac":obj["ac_id"],"criterion_sha256":fingerprint(obj),"assertions":obj["assertions"],
                     "technical_evidence":state,"finding":finding,"ledger":status,"evidence":evidence}
    ac = {v["id"]:{"standard":v["baseline_acceptance"],
                   "cases":[k for k,r in rows.items() if r["ac"]==v["id"]],
                   "signature":ledger["nodes"]["SIGN-"+v["id"].replace("-","")]}
          for v in specification["acceptance"]}
    scenarios = {}
    for obj in specification["scenarios"]:
        key = obj["id"]
        refs = technical["evidence_groups"][key.lower().replace("-","")]
        for entry in refs:
            content(entry)
        scenarios[key] = {"capability":obj["capability"],"criterion_sha256":fingerprint(obj),"steps":len(obj["steps"]),
                          "ledger":ledger["nodes"][obj["task"]],"observations":refs}
    assert len(rows)==54 and len(ac)==18 and all(len(a["cases"])==3 for a in ac.values())
    assert len(scenarios)==6 and sum(s["steps"] for s in scenarios.values())==126
    return dict(baseline=ledger["baseline"],standards=source,legacy_matrix=historic,
                dispatch=pointer["ledger"],cases=rows,acceptance=ac,scenarios=scenarios,
                technical_counts=dict(Counter(r["technical_evidence"] for r in rows.values())))


if __name__ == "__main__":
    result=build()
    atomic(RUN/"system-acceptance.json",encoded(result))
    print(result["technical_counts"])
