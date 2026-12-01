"""Read public development inputs only and verify source preservation and counterfactual rotations."""
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from seal_serialized_development_040 import AREA,ARMS
from verify_serialized_development_suffix_040 import unpack
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def verify():
    protocol=ref(AREA/"protocol.json");p=read(checked(protocol))
    commit=read(checked(p["commitment"]));packet=read(checked(p["packets"]))
    assert p["scorer"]==ref(Path(__file__).with_name("verify_serialized_development_040.py").resolve())
    assert p["driver"]==ref(Path(__file__).with_name("run_serialized_development_040.py").resolve())
    questions={q["id"]:q for q in read(checked(p["public"]))}
    cases=defaultdict(list);identity=Counter()
    for q in questions.values():
        order=q["orders"][0]
        assert len(set(order))==3 and q["orders"]==[order[j:]+order[:j] for j in range(3)]
        if q["question"].startswith("For "):
            cases[q["question"]].append(q)
        else:
            identity[q["question"]]+=1
            assert set((q["doc"]["root"],q["doc"]["scope"])) < set(order)
    assert len(cases)==4 and len(identity)==2 and all(v==4 for v in identity.values())
    for qset in cases.values():
        assert len(qset)==len({q["doc"]["text"] for q in qset})==4
        assert len({(q["doc"]["root"],q["doc"]["scope"]) for q in qset})==1
        assert all(q["orders"]==qset[0]["orders"] for q in qset)
    rows={};headers=set();used=set();counts=Counter();by_budget=defaultdict(list)
    for r in packet["keys"]:
        i,m,s,a=[r[k] for k in ("id","mode","seed","arm")]
        key=i,m,s,a;assert key not in rows
        sample=questions[i];doc=sample["doc"];order=sample["orders"][s-42]
        if a=="baseline":
            doc=dict(doc,text="No retrieved records.",scope="session",root="snapshot/session")
        else:
            doc=dict(doc,text=doc["text"][:640] if m=="fixed" else doc["text"])
        v=packet["prompts"][r["prompt"]]
        assert sha256(v["text"].encode()).hexdigest()==r["prompt"]
        headers.add(unpack(v["text"],doc,sample["question"],order,a))
        by_budget[m].append(v["token_count"])
        rows[key]=r["prompt"];used.add((r["prompt"],s));counts[m+"/"+a]+=1
    assert len(headers)==1 and set(rows)=={(i,m,s,a) for i in questions for m in commit["modes"] for s in commit["seeds"] for a in ARMS}
    for i in questions:
        for s in commit["seeds"]:
            assert rows[i,"fixed",s,"baseline"]==rows[i,"free",s,"baseline"]
            for m in commit["modes"]:assert len({rows[i,m,s,a] for a in ARMS})==4
    parser=ref(AREA/"scorer-parser-addendum.json")
    assert read(checked(parser))["protocol"]==protocol and read(checked(parser))["program"]==ref(Path(__file__).with_name("verify_serialized_development_suffix_040.py").resolve())
    return immutable(AREA/"input-review.json",dict(program=ref(Path(__file__).resolve()),protocol=protocol,parser=parser,
        commitment=p["commitment"],sealed_packet_file=p["packets"],candidate=p["candidate"],subject=p["subject"],
        logical_cells=len(rows),per_budget_and_arm=counts,counterfactual_families=len(cases),identity_questions=sum(identity.values()),
        unique_prompt_and_seed=len(used),unique_rendered_texts=len(packet["prompts"]),input_token_range={k:[min(v),max(v)] for k,v in by_budget.items()},
        would_exceed_frozen_budget=sum(n+2>1024 for v in by_budget.values() for n in v),model_calls_in_input_review=0,
        scope="Public input and native tokenizer counts only. The encrypted oracle and source state database were not opened by this review."))


if __name__=="__main__":print(verify())
