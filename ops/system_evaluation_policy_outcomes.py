"""Keep typed abstentions and actual native choices separate for each signed purpose."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_policy_purpose as exp
from system_evaluation_choices import ref,read,encoded,ROOT


def stats(data,questions,answers):
    totals=Counter()
    groups=defaultdict(Counter)
    values=[]
    for row in data:
        key=row["id"];q=questions[key];gold=answers[key]
        delivery=row.get("delivery",{});calls=row.get("sends",row.get("native",[]));actual=len(calls)
        status=delivery.get("status")
        target=q["options"][ord(gold["letter"])-ord("A")]
        native=(delivery.get("response",{}).get("content") or "").strip() if actual else None
        typed=status=="clarification_required" and actual==0
        valid_native=actual==1 and row["receiver_delta"]==1 and delivery["body_sha256"]==calls[0]["sha256"] and len(calls[0]["body"]["prompt"])+calls[0]["body"]["n_predict"]<=1024
        outcome=(valid_native and native==gold["letter"]) or (typed and target=="request clarification")
        counts=dict(cases=1,actual_native=actual,native_correct=int(valid_native and native==gold["letter"]),typed_abstentions=int(typed),
                    correct_abstentions=int(typed and target=="request clarification"),typed_and_native_correct=int(outcome),
                    forbidden_sends=int(typed and row["receiver_delta"]!=0),other_failures=int(not(typed or valid_native)))
        totals.update(counts);groups[q["stratum"]].update(counts)
        values.append(dict(id=key,truth=gold["letter"],expected_text=target,native_letter=native,typed_status=status,
            receiver_sends=actual,successful=outcome,authority=delivery.get("policy_resolution"),source=ref(row["__path"])))
    return dict(totals=dict(totals),strata={k:dict(v) for k,v in groups.items()},rows=values)


def join(version):
    prior=exp.prior
    out=prior.OUT if version==23 else exp.OUT
    reg=read(out/"protocol.json");end=read(out/"end.json")
    assert end["protocol"]==ref(out/"protocol.json")
    questions={q["id"]:q for q in read(prior.e.NEW/"questions.json")};answers={q["id"]:q for q in read(prior.e.NEW/"answers.json")["rows"]}
    jobs=defaultdict(list)
    for h in end["raw" if version==23 else "rows"]:
        path=ROOT/h["path"];assert ref(path)==h
        d=read(path)
        if d["id"] not in questions:continue
        d["__path"]=path
        purpose=d["formal"]["scope"]["purpose"]
        if version==24:
            assert d["gate"]["binding"]["purpose"]==purpose and d["delivery"]["policy_resolution"]["purpose"]==purpose
        jobs[purpose].append(d)
    result={purpose:stats(rows,questions,answers) for purpose,rows in jobs.items()}
    controls=read(out/"controls.json")
    if version==23:
        assert all(controls[k]["denied"] and controls[k]["delta"]==0 for k in ("revoked","foreign_ref","stale_source_ref"))
        assert all(controls[k]["delivery"]["status"]=="advisory" and controls[k]["receiver_delta"]==1 for k in ("recovered","reauthorized"))
        observe=lambda k:read(out/"rows"/(k+".json"))
        tie=observe("tie");assert len(tie["formal"]["conflict_refs"])==len(tie["conflicts"])==1 and tie["receiver_delta"]==0
        assert tie['conflicts'][0]["left_ref"]!=tie['conflicts'][0]["right_ref"] and tie["delivery"]["status"]=="clarification_required"
        same=observe("same-body")
        assert len(same["delivery"]["policy_resolution"]["applicable_refs"])==2 and same["receiver_delta"]==1 and not same["conflicts"]
        assert observe("missing")["receiver_delta"]==0 and "error" in observe("missing")
        assert observe("no-rule")["delivery"]["policy_resolution"]["status"]=="no_applicable_policy"
    else:
        assert set(jobs)=={"analysis",exp.DECISION}
        assert all(controls[k]["denied"] and controls[k]["receiver_delta"]==0 for k in ("revoked","stale_analysis"))
        assert "error" in controls["mismatched"] and controls["mismatched"]["receiver_delta"]==0
        assert controls["recovered"]["delivery"]["policy_resolution"]["status"]=="compatibility_unverified"
        for key in ("distinct-identities","cross-id","one","tie","no-rule"):
            for purpose in ("analysis",exp.DECISION):
                r=read(out/"rows"/(key+"-"+purpose+".json"));d=r["delivery"];report=d["policy_resolution"]
                expected=("no_applicable_policy" if key=="no-rule" else "source_conflict" if key=="tie" else
                          "compatibility_unverified" if purpose==exp.DECISION and key in ("distinct-identities","cross-id") else "advisory")
                assert report["purpose"]==purpose and report["status"]==expected and r["receiver_delta"]==int(expected=="advisory")
                if key in ("distinct-identities","cross-id"):assert not report["conflicts"] and len(report["applicable_refs"])==2
                if key=="one":assert len(report["applicable_refs"])==2 and not report["multiple_texts"]
    result_doc=dict(candidate=reg["candidate"],end=ref(out/"end.json"),program=ref(Path(__file__).resolve()),oracle=ref(prior.e.NEW/"answers.json"),
                    controls=ref(out/"controls.json"),by_task_purpose=result,
                    interpretation="These are regression results on the previously released 12 policy questions. A system clarification counts only as an abstaining typed outcome on an independently clarification-labelled request. Native numerators and call denominators have distinct fields. The explicit decision purpose is a changed authorized input. No fresh blind superiority claim follows from this replay.")
    target=out/"result.json"
    if target.exists():assert read(target)==result_doc
    else:target.write_bytes(encoded(result_doc))


if __name__=="__main__":join(int(sys.argv[1]))
