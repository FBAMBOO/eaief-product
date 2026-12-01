"""Score the independent local discovery panel after candidate, output and expectations are sealed."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys


def pin(path):
    return sha256(path.read_bytes()).hexdigest()


def score(folder,submission,observation,output):
    commitment=json.loads((folder/"commitment.json").read_bytes())
    expected=folder/"revealed-expectations.json"
    inputs=folder/"released-inputs.json"
    assert pin(expected)==commitment["commitments"]["expectations"]["sha256"]
    assert pin(inputs)==commitment["commitments"]["inputs"]["sha256"]
    evidence=json.loads(observation.read_bytes())
    assert pin(submission)==evidence["submission_sha256"]
    predictions=json.loads(submission.read_bytes())
    truth=json.loads(expected.read_bytes())
    assert len(predictions)==len(truth)==commitment["cases"]
    by_id={x["case_id"]:x for x in predictions}
    assert len(by_id)==len(truth) and set(by_id)=={r["case_id"] for r in truth}
    input_family={r["case_id"]:r["profile"] for r in json.loads(inputs.read_bytes())}
    checks=[]
    groups=defaultdict(list)
    for ref in truth:
        key=ref["case_id"]
        actual=by_id[key]
        assert actual["profile"]==ref["profile"]==input_family[key]
        details={}
        for phase in ("first","final","given"):
            want=ref[phase]
            got=actual[phase]
            mandatory=set(want["required"])
            proposed=set(got["required"])
            details[phase]=dict(missing=sorted(mandatory-proposed),unexpected=sorted(proposed-mandatory),
                              recall=len(mandatory&proposed)/len(mandatory),exact=want==got,
                              missed_required_evidence=sorted(set(want["supporting_fact_ids"])-set(got["supporting_fact_ids"])),
                              expected=want["disposition"],actual=got["disposition"],
                              hard_false_pass=got["disposition"]=="established" and want["disposition"]!="established",
                              false_block=want["disposition"]=="established" and got["disposition"]!="established")
        full=set(ref["final"]["required"])
        initial_recall=len(set(actual["first"]["required"]) & full)/len(full)
        conflicts=actual["diagnostics"]["final"]["conflicts"]
        root_observation=[row["distinct_declared_roots"] for row in conflicts]
        root_expected=[] if ref["distinct_conflict_roots"] is None else [ref["distinct_conflict_roots"]]
        passed=(all(row["exact"] for row in details.values())
                and initial_recall>=commitment["criteria"]["per_profile"]["first_recall_against_final_floor"]
                and root_observation==root_expected)
        check=dict(case_id=key,profile=ref["profile"],phases=details,first_vs_full=initial_recall,
                   conflict_roots_expected=root_expected,conflict_roots_actual=root_observation,passed=passed)
        checks.append(check);groups[ref["profile"]].append(check)
    assert len(groups)==48 and all(len(rows)==8 for rows in groups.values())
    families={}
    for family,rows in sorted(groups.items()):
        families[family]=dict(cases=len(rows),passed=sum(r["passed"] for r in rows),
            first_vs_full=sum(r["first_vs_full"] for r in rows)/len(rows),
            given_exact=sum(r["phases"]["given"]["exact"] for r in rows),
            false_blocks=sum(p["false_block"] for r in rows for p in r["phases"].values()),
            hard_false_passes=sum(p["hard_false_pass"] for r in rows for p in r["phases"].values()))
    output.mkdir(parents=True,exist_ok=False)
    (output/"per-case.json").write_bytes(json.dumps(checks,indent=2).encode()+b"\n")
    (output/"per-family.json").write_bytes(json.dumps(families,indent=2).encode()+b"\n")
    summary=dict(cases=len(truth),families=len(families),passing_cases=sum(c["passed"] for c in checks),
                 failing_families=[k for k,v in families.items() if v["passed"]!=v["cases"]],
                 inputs_sha256=pin(inputs),gold_sha256=pin(expected),predictions_sha256=pin(submission),
                 per_case_sha256=pin(output/"per-case.json"),per_family_sha256=pin(output/"per-family.json"))
    (output/"summary.json").write_bytes(json.dumps(summary,indent=2).encode()+b"\n")
    print(summary["cases"],summary["passing_cases"],len(summary["failing_families"]))


if __name__=="__main__":
    score(*(Path(arg).resolve() for arg in sys.argv[1:]))
