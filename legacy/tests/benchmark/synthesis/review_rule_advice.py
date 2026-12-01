"""Audit 42 T02 local model drafts, the independently governed delivery and original source text."""
from collections import Counter
from contextlib import closing,ExitStack
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/"evidence/isolated-development/20261130"
def pin(b):return sha256(b).hexdigest()

def run(out):
    source=BASE/"analysis/rule-advice-002";report=json.loads((source/"manifest.json").read_bytes())
    for name,h in report["raw"].items():assert pin((source/name).read_bytes())==h
    reg=json.loads((source/"registration.json").read_bytes())
    text=next((ROOT/".runtime/verified/F11/input_v1").glob("DEL-07_*.md"))
    assert pin(text.read_bytes())==reg["source"]
    original=text.read_text("utf-8-sig").splitlines()
    policy={k:next((n,t) for n,t in enumerate(original,1) if t.startswith("| "+k+"@")) for k in ("SRC-policy","SRC-ssrs","SRC-decision")}
    assert "Exclude training." in policy["SRC-policy"][1] and "count training in denominator" in policy["SRC-ssrs"][1] and "Validation of v2 Authority" in policy["SRC-decision"][1]
    target={"numerator":"exclude","denominator":"exclude","legacy_denominator":"include","repair":"unknown"}
    dataset=json.loads((ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json").read_bytes())
    gold=next(v for v in dataset["tasks"] if v["id"]=="T02")["expected"]
    final_counts=Counter();grades=Counter();keys=set()
    with ExitStack() as stack:
        def opened(path):return stack.enter_context(closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)))
        fresh=opened(source/"observations.sqlite")
        old={n:opened(BASE/n/"observations.sqlite") for n in ("matrix","matrix-concise")}
        for arm,seed,b,draft_grade,delivery_grade,old_bytes in fresh.execute("SELECT variant,seed,observation,draft_grade,published_grade,original_rounds FROM cells"):
            assert (arm,seed) not in keys;keys.add((arm,seed))
            record=json.loads(b);q=record["model_request"]["prompt"];returned=record["retrieval"]["returned"]
            statements=[json.loads(v) for v in re.findall(r'"statement"\s*:\s*("(?:[^"\\]|\\.)*")',q)]
            assert set(statements)=={policy[k][1] for k in returned} and len(statements)==len(returned)
            assert gold not in q and "Rating" not in q and "oracle" not in q.lower() and "full_match" not in q
            draft=json.loads(record["model_response"]["content"])
            assert draft==record["model_draft"] and set(draft)==set(target)
            assert all(v=="unknown" for v in draft.values()) and record["draft_authority"] is False
            grades[draft_grade]+=1
            final=record["final"]
            if len(returned)==3:
                assert final["status"]=="cited" and final["facts"]==target
                assert len(final["citations"])==3
                for citation in final["citations"]:
                    line=policy[citation["key"]][0]
                    assert citation["line"]==line and citation["file_sha256"]==pin(text.read_bytes()) and citation["sha256"]==returned[citation["key"]]["content_sha256"]
                assert delivery_grade=="correct_cited"
            else:
                assert arm=="baseline" and not returned and final["status"]=="pending_verification" and final["facts"] is None and final["citations"]==[]
                assert delivery_grade=="correct_abstention"
            final_counts[final["status"]]+=1
            for name,prior in json.loads(old_bytes).items():
                raw,=old[name].execute("SELECT response FROM cells WHERE task='T02' AND variant=? AND seed=?",(arm,seed)).fetchone()
                assert pin(raw)==prior["response"]
    assert keys==set(tuple(k) for k in reg["keys"]) and len(keys)==42 and grades=={"incomplete_or_abstained":42}
    assert final_counts=={"cited":39,"pending_verification":3}
    controls=json.loads((source/"controls.json").read_bytes())
    for name,doc in controls.items():
        if name in ("normal","draft_unavailable"):assert doc["final"]["facts"]==target
        else:assert doc["final"]["facts"] is None and doc["final"]["status"]=="pending_verification" and not doc["final"]["citations"]
    assert set(controls["owner_unavailable"]["retrieval"]["returned"])=={"SRC-policy","SRC-ssrs"}
    assert not controls["reader_ended"]["retrieval"]["returned"]
    assert controls["draft_unavailable"]["model_draft"] is None
    evidence=dict(subject=pin((source/"manifest.json").read_bytes()),archived_source=pin(text.read_bytes()),
                  original_lines={k:v[0] for k,v in policy.items()},observed_cells=len(keys),original_model_responses_verified=len(keys)*2,
                  draft_counts=grades,delivery_counts=final_counts,control_results={k:v["final"]["status"] for k,v in controls.items()},
                  scope="Read-only independent assessment of this synthetic date and conditions; no formal scoring")
    out.mkdir(parents=True,exist_ok=False)
    (out/"review.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),"utf8")
    print(len(keys),dict(final_counts),len(controls))

if __name__=="__main__":run(Path(sys.argv[1]))
