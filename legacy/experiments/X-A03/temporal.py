"""Replay the original P03 bitemporal truth table, new denial cases, and published QA panel."""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from catalog import resolve, row_digest


def run(out, panel):
    results=[]
    p03=dict(tenant="a",source="sql",id=1,metric="amount",as_of=2,known_at=5)
    maps={"sql":{"n":"amount"}}
    base=dict(tenant="a",source="sql",id=1,field="n",valid_from=0,valid_until=10,active=True)
    history=[base|dict(known=1,known_until=5,version=1,value=1),
             base|dict(known=5,known_until=None,version=2,value=2),
             base|dict(known=5,known_until=None,version=3,value=3,valid_from=10,valid_until=20)]
    def test(name,rows,query,want,value=None,witness_rows=None):
        # The fixed synthetic test protocol declares this source evidence. A test
        # may independently withhold it or attest different immutable contents.
        certified = rows if witness_rows is None else witness_rows
        witnesses = {row_digest(r) for r in certified if r.get("active") is True}
        ans=resolve(rows,maps,{},query,verified_rows=witnesses)
        results.append(dict(case=name,query=query,input_rows=rows,verified_rows=sorted(witnesses),expected=[want,value],actual=ans))
        assert (ans["status"],ans.get("value"))==(want,value),name
        if want=="fact":
            assert ans["dependency"]==[query["tenant"],query["source"],query["id"],ans["version"],"n"]
    for a,k,v in [(0,0,None),(2,1,1),(2,4,1),(2,5,2),(9,5,2),(10,5,3),(20,5,None)]:
        test(f"E1/P03/{a}/{k}",history,p03|dict(as_of=a,known_at=k),"fact" if v is not None else "unavailable",v)
    # Current authority state comes from the trusted source snapshot for new use,
    # independently of the requested time. Historical replay does not undo it.
    revoked=[r|dict(current_authorized=False) if r["version"]==1 else r for r in history]
    test("current_revision_denial_blocks_historical_lookup",revoked,p03|{"known_at":4},"unavailable")
    test("other_authorized_revision_remains",revoked,p03,"fact",2)
    revoked2=[r|dict(current_authorized=False) if r["version"]==2 else r for r in history]
    test("E1/P03/current_rev2_withdrawal",revoked2,p03,"unavailable")
    test("other_valid_slice_after_withdrawal",revoked2,p03|{"as_of":11},"fact",3)
    tombstone=base|dict(version=4,known=17,active=False,value=None)
    test("cannot_rewind_object_tombstone",history+[tombstone],p03|{"known_at":4},"unavailable")
    test("tombstone_other_tenant",history+[tombstone|{"tenant":"b"}],p03,"fact",2)
    test("recording_gap", [history[0]],p03,"unavailable")
    test("overlap_current_recorded_ranges",[history[0]|{"known_until":8},history[1]],p03,"conflict")
    test("overlap_valid_ranges",history+[history[2]|dict(valid_from=1,valid_until=12)],p03,"conflict")
    test("unknown_lifecycle", [history[1]|{"active":None}],p03,"degraded")
    test("known_interval_reversed", [history[1]|{"known_until":4}],p03,"degraded")
    test("unverified_active", [history[1]|{"verified":False}],p03,"degraded")
    test("corrected_version_no_fallback", [history[0],history[1]|dict(current_authorized=False)],p03,"unavailable")
    test("identical_copy_is_same_fact", [*history,history[1]],p03,"fact",2)
    test("missing_verifier_witness", [history[1]],p03,"degraded",witness_rows=[])
    test("changed_after_verification", [history[1]|{"value":700}],p03,"degraded",witness_rows=[history[1]])
    test("self_declared_unverified_bytes",[history[1]|{"verified":True}],p03,"degraded",witness_rows=[])
    test("explicit_unknown_validation",[history[1]|{"verified":None}],p03,"degraded")
    test("authorized_exact_witness_at_source",[history[1]],p03,"fact",2,witness_rows=[history[1]])
    overlap=history[2]|dict(valid_from=8,valid_until=20)
    effective_overlap=p03|dict(as_of=9)
    test("withdrawn_interval_cannot_create_conflict",
         [history[1]|{"current_authorized":False},overlap],effective_overlap,"fact",3)
    test("reverse_processing_order_same_authorized_fact",
         [overlap,history[1]|{"current_authorized":False}],effective_overlap,"fact",3)
    test("still_authorized_overlap_is_ambiguous",[history[1],overlap],effective_overlap,"conflict")
    test("identical_intervals_with_two_verified_claims",[history[1],history[1]|{"value":99}],p03,"conflict")
    test("overlap_one_absent_verifier",[history[1],overlap],effective_overlap,"fact",3,witness_rows=[overlap])
    implicit1={k:v for k,v in history[0].items() if k!="known_until"}
    implicit2={k:v for k,v in history[1].items() if k!="known_until"}
    test("withheld_permission_no_fallback_implicit",
         [implicit1,implicit2|{"current_authorized":False}],p03,"unavailable")
    test("later_verified_correction_before_cutoff", [implicit1,implicit2|{"current_authorized":False}],
         p03|dict(known_at=4),"fact",1)
    test("no_fallback_to_closed_explicit_interval",
         [history[0],history[1]|{"current_authorized":False}],p03,"unavailable")
    test("same_revision_contradictory_authority", [history[1],history[1]|{"current_authorized":False}],
         p03,"unavailable")
    test("both_overlapping_candidates_withdrawn",
         [history[1]|{"current_authorized":False},overlap|{"current_authorized":False}],effective_overlap,"unavailable")
    raw="".join(json.dumps(x,ensure_ascii=False)+"\n" for x in results)
    (out/"temporal.jsonl").write_text(raw,encoding="utf8")
    regress=[]
    frozen_panel=panel.read_bytes()
    assert hashlib.sha256(frozen_panel).hexdigest()=="89f68255953f13229837980f62de851b7768b8d238323bf96ed60ad24b994651"
    # These independently sealed rows are the authority only for this synthetic
    # regression. Their unchanged content is compared with the rows queried.
    for line in frozen_panel.splitlines():
        case=json.loads(line)
        mp=case["mappings"]
        for name,alias in (("none",{}),("partial",{next(iter(mp)):mp[next(iter(mp))]}),("rich",mp)):
            witnesses={row_digest(r) for r in case["rows"] if r.get("active") is True}
            actual=resolve(case["rows"],mp,alias,case["query"],verified_rows=witnesses)
            assert actual["status"]==case["status"] and actual.get("value")==case["value"]
            if actual["status"]=="fact":
                assert actual["dependency"]==[case["query"]["tenant"],case["query"]["source"],case["query"]["id"],actual["version"],actual["field"]]
            regress.append(dict(case=case["case"],profile=name,actual=actual,expected=[case["status"],case["value"]]))
    (out/"prior-independent-regression.jsonl").write_text("".join(json.dumps(x)+"\n" for x in regress),encoding="utf8")
    print(len(results), "bitemporal and current-authority probes;",len(regress),"previous independent cases")


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("output",type=Path);p.add_argument("published_panel",type=Path)
    a=p.parse_args();run(a.output,a.published_panel)
