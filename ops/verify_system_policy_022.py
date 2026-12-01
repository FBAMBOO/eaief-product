"""Check both 022 native policy panels and the treatment's uncertainty semantics against independent commitments."""
from collections import Counter,defaultdict
from pathlib import Path
from zipfile import ZipFile
import hashlib,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ROOT,read,ref,checked,save,digest
from verify_system_variation_reveal import reveal

def verify():
    publication=reveal();ev=OUT.parent/"evaluation";home=ev/"policy-product-022";reg=ref(home/"protocol.json");end=ref(home/"run-001/end.json");p,e=read(checked(reg)),read(checked(end))
    assert e["protocol"]==reg and read(checked(publication))["predictions"]==e["panels"]["unseen"]
    with ZipFile(checked(p["candidate"])) as arc:assert all(digest(arc.read(k))==v for k,v in p["candidate_members"].items())
    raw=[publication,reg,end];starts=[];ends=[];summary={};markers=Counter()
    for mode,no in (("unseen","002"),("replay","001")):
        qref=ref(ev/("policy-holdout-"+no)/"questions.json");answer=ref(ev/("policy-holdout-"+no)/"answers.json");lock=read(ev/("policy-holdout-"+no)/"commitment.json")
        assert answer["sha256"]==lock["oracle_plaintext_sha256"]
        gold={r["id"]:r for r in read(checked(answer))["rows"]};qs={r["id"]:r for r in read(checked(qref))};sealed=e["panels"][mode];m=read(checked(sealed))
        raw.extend([qref,answer,sealed,*m["artifacts"]]);ncase=12 if mode=="unseen" else 48;assert len(m["rows"])==len(m["artifacts"])==2*ncase
        pred={(r["id"],r["arm"]):r for r in m["rows"]};assert len(pred)==2*ncase;by=defaultdict(Counter);ambiguity=Counter()
        for f in m["artifacts"]:
            d=read(checked(f));gid,arm=d["id"],d["arm"];q=qs[gid];o=pred[gid,arm];assert o["error"] is None and o["answer"]==d["answer"]
            assert d["question"]==q["question"] and d["options"]==q["options"]
            assert len(d["sends"])==1;sent=d["sends"][0];message=sent["body"];delivery=d["delivery"];res=delivery["response"]
            assert hashlib.sha256(json.dumps(message,sort_keys=True,separators=(",",":")).encode()).hexdigest()==delivery["body_sha256"]==sent["sha256"]
            assert message["seed"]==42 and not message["cache_prompt"] and message["n_predict"]==2 and message["grammar"]=="root ::= [ABCD]"
            assert len(message["prompt"])==d["input_tokens"]==delivery["input_tokens"] and d["input_tokens"]+2<=1024
            assert sent["response"]==res and res["content"].strip()==d["answer"]
            text=[json.loads(line) for line in d["prompt"].splitlines() if line.startswith('{"kind"')]
            delivered=[json.loads(t["text"]) for t in text if t["kind"]=="policy_clause"]
            applied=[v for v in q["documents"] if v["site"] in ("*",q["site"]) and v["role"] in ("*",q["role"]) and v["topic"]==q["topic"] and v["known_at"]<=q["as_of"] and v["valid_from"]<=q["as_of"]<v["valid_to"]]
            assert sorted([[v["id"],v["revision"]] for v in applied] if mode=="unseen" else [v["id"] for v in applied])==gold[gid]["applicable"]
            assert len(text)==len(delivered)+1 and {v["root"] for v in text if v["kind"]=="policy_scope"}=={"r0"}
            assert sorted(delivered,key=lambda v:(v["id"],v["revision"]))==sorted(q["documents"] if arm=="native_full" else applied,key=lambda v:(v["id"],v["revision"]))
            assert all(z["text"] in res["prompt"] or json.dumps(z["text"],ensure_ascii=False)[1:-1] in res["prompt"] for z in text)
            correct=d["answer"]==gold[gid]["letter"] and not res["truncated"];by[arm]["correct"]+=correct;by[arm]["n"]+=1;by[arm]["input"]+=d["input_tokens"];by[arm]["output"]+=res["tokens_predicted"]
            if arm=="scoped" and len(applied)!=1:
                cl="conflicting" if applied else "empty";ambiguity[cl]+=1;ambiguity[cl+"_correct"]+=correct
                record=d["formal"];signals=record["conflict_refs"] if applied else record["unresolved_gap_refs"]
                markers[mode+"_"+cl+"_with_explicit_reference"]+=bool(signals)
            starts.append(o["started"]);ends.append(o["finished"]);assert p["registered_at"]<=o["started"]<=o["finished"]<=m["sealed_at"]
        summary[mode]=dict(arms={k:dict(v) for k,v in by.items()},exception_routing=dict(ambiguity))
    boundaries=read(checked(e["boundaries"]));raw.append(e["boundaries"]);b={o["task"]:o["observed"] for o in boundaries}
    assert set(b)=={"legacy","missing","bad_clause","no_match","revisions","untyped"}
    assert b["legacy"]["full"]["prompt"]==b["legacy"]["default"]["prompt"]
    for task,arm in (("missing","default"),("bad_clause","default"),("untyped","explicit_policy")):assert b[task][arm]["error"] and b[task][arm]["receiver_delta"]==0
    def clauses(task):return [json.loads(json.loads(s)["text"]) for s in b[task]["default"]["prompt"].splitlines() if s.startswith('{"kind":"policy_clause"')]
    assert not clauses("no_match");versions=clauses("revisions");assert len(versions)==2 and len({(k["id"],k["revision"]) for k in versions})==1 and len({k["text"] for k in versions})==2
    withdrawal=[]
    for f in e["revocations"]:raw.append(f);withdrawal+=read(checked(f))
    assert len(withdrawal)==8 and all(r["withdrawn"] and r["receiver_delta"]==0 for r in withdrawal)
    note=f"Frozen original 48-question regression and the withheld 12-question variation panel used 120 actual model calls on the package default or explicit full. Results {summary}. Two distinct contradictory texts at the same ID/revision survived; the emitted structured decision has no positive uncertainty references on the observed unresolved fixture classes: {dict(markers)}. Withdrawn scopes blocked all eight checks. This bounds the observed routing result and leaves explicit uncertainty state open."
    return save("policy-product-022",dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes={"W12-T04":dict(status="PARTIAL",criteria={"policy integration":note})},summary=summary,explicit_uncertainty=dict(markers),ordinary_controls=6,run_binding=dict(candidate=p["candidate"],dataset=p["unseen"],runner=p["driver"],raw=raw,registered_at=p["registered_at"],started_at=min(starts),ended_at=max(ends),window_sources=[reg,end,*e["panels"].values()],isolation="Isolated 022 ordinary product context service and local tokenizer/model; old and newly withheld panels separated.",data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
