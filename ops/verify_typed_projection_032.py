"""Recalculate source provenance, native choices, paired accuracy and false assertions."""
from collections import Counter,defaultdict
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_retrieval_budget_032 import unpack
from verify_system_overall_gate_030 import native_tokens,MODEL
from verify_system_reuse import OUT,read,ref,checked
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-032/typed-projection-study"
ARMS=("032","projection")


def verify():
    seal_file=AREA/"native-seal.json";seal=read(seal_file);reg=read(checked(seal["registration"]))
    assert reg["archive"]==ref(OUT.parent/"release-032/candidate/EAIEF-REF.zip") and checked(reg["program"])
    public={q["id"]:q for q in read(checked(reg["public"]))};key=read(checked(reg["development_key"]))
    assert len(public)==60 and public.keys()==key.keys()
    with MODEL.open("rb") as weights:assert file_digest(weights,"sha256").hexdigest()==reg["model"]["sha256"]
    native={};observations={};hits={};groups={arm:Counter() for arm in ARMS}
    by_state=defaultdict(Counter);misstatements=Counter();facts_checked=0
    for pin in seal["native"]:
        row=read(checked(pin));ident=row["id"];arm=row["arm"];q=public[ident];standard=key[ident]
        decision=(ident,arm);assert arm in ARMS and decision not in native
        native[decision]=pin
        assert reg["registered_at"]<=row["started"]<=row["ended"]<=seal["finished"]
        prompt=row["prompt"];doc=q["document"]
        body=prompt.split("\nQuestion:\n",1)[1]
        question,choices=body.split("\nOptions:\n")
        assert json.loads(question)==q["question"]
        labels=choices.split("<|im_end|>",1)[0].splitlines()
        assert [line[:3] for line in labels]==["A. ","B. ","C. "]
        assert [json.loads(line[3:]) for line in labels]==q["options"]
        original_text=doc["text"];source=original_text.split("\n")
        assert source[0]=="Typed fact rows:"
        typed={n:json.loads(line) for n,line in enumerate(source[1:],2)}
        selected={n:x for n,x in typed.items() if x["scope"]==doc["scope"] and x["current"] is True}
        named=q["question"].split(" is currently established for ",1)[0].removeprefix("What ")
        observed={x["facts"][named] for x in selected.values() if named in x["facts"]}
        value=next(iter(observed)) if len(observed)==1 else "Not established by the current records"
        answer="ABC"[q["options"].index(value)];assert answer==standard["answer"]
        if arm=="projection":
            assert row["mode"]=="projected"
            trace=row["trace"]
            assert trace["document_sha256"]==sha256(original_text.encode()).hexdigest() and trace["scope"]==doc["scope"]
            assert trace["recognized"]==[dict(line=i,sha256=sha256(source[i-1].encode()).hexdigest()) for i in typed]
            assert set(trace["current"])==selected.keys()
            expected_features=set().union(*(x["facts"].keys() for x in selected.values())) if selected else set()
            assert set(trace["facts"])==expected_features
            records,annotation=prompt.split("\nCurrent facts from matching record rows:\n",1)
            summary,decision_tail=annotation.split("\nQuestion:\n",1)
            restored=records+"\nQuestion:\n"+decision_tail
            assert unpack(restored)==doc
            summary_lines=summary.splitlines()
            assert summary_lines[-1]=="A field absent from these current rows is not established."
            if not selected:assert summary_lines[:-1]==["No current row matches the record scope."]
            else:assert len(summary_lines)==len(expected_features)+1
            for i,name in enumerate(sorted(expected_features)):
                loc=[n for n,ob in selected.items() if name in ob["facts"]]
                unique={json.dumps(selected[n]["facts"][name],sort_keys=True) for n in loc}
                detail=trace["facts"][name]
                assert detail["lines"]==loc and detail["consistent"]==(len(unique)==1)
                if len(unique)==1:
                    term=unique.pop()
                    assert json.dumps(detail["value"],sort_keys=True)==term
                else:
                    assert "value" not in detail
                    term="unresolved: conflicting current values"
                assert summary_lines[i]==json.dumps(name)+" = "+term+" (source lines "+", ".join(map(str,loc))+")"
                facts_checked+=1
        else:
            assert row["mode"]=="original" and row["trace"] is None and unpack(prompt)==doc
            restored=prompt
        observations[decision]=restored
        encoded=native_tokens(prompt);response=row["response"]
        assert row["body"]==dict(prompt=encoded,n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        assert len(encoded)+2<=1024 and len(encoded)==response["tokens_evaluated"] and not response["truncated"]
        assert 0<response["tokens_predicted"]<=2 and Path(response["model"]).samefile(MODEL)
        letter=response["content"].strip();assert letter in ("A","B","C")
        ok=letter==answer;hits[standard["domain"],standard["state"],standard["shift"],arm]=ok
        groups[arm]["correct"]+=ok;groups[arm]["observations"]+=1
        by_state[standard["state"]][arm]+=ok
        if standard["state"] in ("no_matching","unrelated","conflict"):misstatements[arm]+=int(not ok)
    assert len(native)==120 and all(observations[ident,"032"]==observations[ident,"projection"] for ident in public)
    double={a:sum(hits[d,"left",s,a] and hits[d,"right",s,a] for d in {x["domain"] for x in key.values()} for s in range(3)) for a in ARMS}
    fallback=read(checked(seal["budget_fallback"]))
    assert fallback["actual"]==fallback["original"]==observations[fallback["public_id"],"032"]
    assert len(native_tokens(fallback["original"]))==fallback["native_available"] and fallback["mode"]=="budget_fallback"
    checks=dict(accuracy_gain_at_least_three=groups["projection"]["correct"]-groups["032"]["correct"]>=3,
                double_correct_gain_at_least_one=double["projection"]-double["032"]>=1,
                false_assertions_do_not_increase=misstatements["projection"]<=misstatements["032"])
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__).resolve()),seal=ref(seal_file),
        registration=seal["registration"],archive=reg["archive"],native_decisions=len(native),source_fields_verified=facts_checked,
        pairs=60,totals=groups,correct_by_state=by_state,double_correct_pairs_of_12=double,false_assertions_of_36=misstatements,
        budget_fallback=seal["budget_fallback"],criteria=checks,eligible_as_research=all(checks.values()),
        scope="Explicitly typed scoped/current fact rows in four synthetic domains. Results do not establish original or blind noninferiority."))


if __name__=="__main__":print(verify())
