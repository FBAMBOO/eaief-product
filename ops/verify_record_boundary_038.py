"""Re-derive answer keys, source boundaries, token fidelity and frozen development gates."""
import ast
from collections import Counter, defaultdict
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_literal_gate_030 import MODEL, literal_ids, vocabulary, decode
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-038/record-boundary"
ARMS=("ordinary","annotated","baseline")


def limits(text):
    notes=[]
    for i,line in enumerate(text.splitlines(),1):
        body=line.split(" ",1)[-1]
        try: root=json.loads(body)
        except json.JSONDecodeError as e:
            notes.append(f"line {i}: JSON unreadable at character {line.index(body)+e.pos+1}")
            continue
        pointers=[]
        def visit(v,path):
            if v is None: pointers.append(path)
            if isinstance(v,dict):
                for key,w in v.items():visit(w,path+"/"+key.replace("~","~0").replace("/","~1"))
            if isinstance(v,list):
                for j,w in enumerate(v):visit(w,f"{path}/{j}")
        visit(root,"")
        if pointers:
            notes.append(f"line {i}: explicitly null at "+json.dumps(pointers,ensure_ascii=False))
    return "; ".join(notes)


def expected(item,meta):
    opts=item["options"];question=item["question"];doc=item["doc"]
    if meta["group"]=="identity":
        field=next(f for f in ("scope","root") if f"exact {f} locator" in question)
        return doc[field]
    records=[s[7:] for s in doc["text"].splitlines() if s.startswith("Active ")]
    assert len(records)==1
    try: current=json.loads(records[0]).get("current")
    except json.JSONDecodeError: current=None
    if current is not None:
        assert current["subject"] in question and current["action"] in question
        status=current["status"]
        assert status in ("granted","forbidden")
        marker=" grants " if status=="granted" else " forbids "
    else: marker=" unestablished."
    return next(o for o in opts if marker in o)



def parser_examples(proposal):
    module=ast.parse(proposal.read_bytes().decode())
    functions=[n for n in module.body if isinstance(n,ast.FunctionDef) and n.name in ("_record_limits","_quote")]
    assert len(functions)==2
    scope={"json":json}
    exec(compile(ast.Module(body=functions,type_ignores=[]),str(proposal),"exec"),scope)
    checks=[
        ('Entry {"a/b":{"~x":[null,false,0,"null"]}}','line 1: explicitly null at ["/a~1b/~0x/0"]'),
        ('Entry {"policy":"null","ok":false,"empty":{}}',''),
        ('Words without a JSON opening.',''),
        ('Array [1,null,{"a":null}]','line 1: explicitly null at ["/1", "/2/a"]'),
        ('Entry {"a":1}\nUnrelated {"b":null}','line 2: explicitly null at ["/b"]'),
        ('Entry {"x": null, "y"','line 1: JSON unreadable at character 22'),
        ('Entry {"status":null,"status":"current"}','')]
    for text,note in checks:
        observed=scope["_record_limits"](text)
        assert observed==note,(text,observed,note)
    return len(checks)


def verify():
    seal=ref(AREA/"end.json");end=read(checked(seal));reg=read(checked(end["registration"]))
    for name in ("candidate","proposal","producer","proposal_builder","data_author","public","rubric","existing_study"):
        checked(reg[name])
    with ZipFile(checked(reg["candidate"])) as z:
        assert {n:sha256(z.read(n)).hexdigest() for n in reg["members"]}==reg["members"]
    with MODEL.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==reg["weight"]
    boundary_examples=parser_examples(checked(reg["proposal"]))
    vocab=vocabulary(MODEL);public={r["id"]:r for r in read(checked(reg["public"]))}
    rubric={r["id"]:r for r in read(checked(reg["rubric"]))};actual={};details=[];seen=set()
    assert public.keys()==rubric.keys() and len(public)==120 and len(end["raw"])==reg["calls"]==360
    for pin in end["raw"]:
        r=read(checked(pin));id_,arm=r["id"],r["arm"];key=(id_,arm);assert key not in actual
        p=r["prompt"];obs=r["response"];body=r["body"];seen.add(p)
        assert reg["registered_at"]<=r["started"]<=r["finished"]<=end["sealed_at"]
        ids=literal_ids(p);assert body["prompt"]==ids and decode(ids,vocab)==p.encode()
        assert dict(body,prompt=[])==dict(prompt=[],seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
        assert sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()==r["wire_sha256"]
        assert Path(obs["model"]).samefile(MODEL) and obs["prompt"]==p and obs["tokens_evaluated"]==len(ids) and len(ids)+2<=1024
        assert not obs["truncated"] and 0<obs["tokens_predicted"]<=2
        letter=obs["content"].strip();assert letter in "ABC" and len(letter)==1
        actual[key]=dict(id=id_,arm=arm,prompt=p,letter=letter,raw=pin,tokens=len(ids))
    scores=defaultdict(Counter);points={};checks=Counter()
    for id_,item in public.items():
        meta=rubric[id_];opts=item["options"]
        answer=expected(item,meta);assert answer==meta["correct"];label="ABC"[opts.index(answer)]
        entries={a:actual[id_,a] for a in ARMS}
        old=entries["ordinary"]["prompt"];annotated=entries["annotated"]["prompt"];base=entries["baseline"]["prompt"]
        head,sep,tail=old.partition("\nOptions:\n");assert sep
        prefix,attrs=head.rsplit("\nSource attributes: ",1)
        assert json.loads(attrs)=={k:v for k,v in item["doc"].items() if k!="text"}
        body=item["doc"]["text"];assert prefix.endswith("Source text:\n"+"\n".join("| "+l for l in body.split("\n")))
        assert ("Question:\n"+json.dumps(item["question"],ensure_ascii=False)+"\n") in old and all(json.dumps(o,ensure_ascii=False) in tail for o in opts)
        note=limits(body)
        assert annotated==(head+("\nSource limits: "+note if note else "")+sep+tail)
        assert "No retrieved records." in base and "\nSource limits: " not in base
        if not note: assert entries["ordinary"]["letter"]==entries["annotated"]["letter"]
        checks.update(unchanged_raw_source=1,unchanged_no_retrieval=1,changed=int(bool(note)),identity_preserved=1,tight_budget_probe=int(bool(note)))
        group,state=meta["group"],meta["state"]
        for arm,entry in entries.items():
            correct=int(label==entry["letter"]);scores[f"{group}/{state}"][arm]+=correct
            points[(group,meta["domain"],state,meta["rotation"],arm)]=correct
            details.append(dict(id=id_,group=group,state=state,arm=arm,expected=label,actual=entry["letter"],correct=correct,raw=entry["raw"]))
    states=("valid","null","partial","absent","unrelated_null","unrelated_partial","historical_only","denied")
    pairs={}
    for state in ("null","partial"):
        pairs[state]={arm:sum(v*points[group,domain,state,rotation,a] for (group,domain,s,rotation,a),v in points.items()
                              if group=="business" and s=="valid" and a==arm) for arm in ARMS}
    def delta(k):return scores[k]["annotated"]-scores[k]["ordinary"]
    criteria=dict(affected_strict_improvement=sum(delta("business/"+s) for s in ("null","partial"))>0,
                  all_business_states_hold=all(delta("business/"+s)>=0 for s in states),
                  business_total_increases=sum(delta("business/"+s) for s in states)>0,
                  identity_groups_hold=all(delta(k)>=0 for k in scores if k.startswith("identity/")),
                  counterfactual_pairs_hold=all(c["annotated"]>=c["ordinary"] for c in pairs.values()))
    assert len(scores)==12 and len(actual)==360
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),registration=end["registration"],sealed=seal,candidate=reg["candidate"],
        proposal=reg["proposal"],scores=scores,paired_complete=pairs,criteria=criteria,eligible=all(criteria.values()),calls=len(actual),distinct_native_requests=len(seen),
        checks=checks,boundary_parser_examples=boundary_examples,duplicate_names="JSON members with duplicate names follow Python last-value semantics. The exact input line stays visible.",outputs=details,scope="Development-only predeclared null/parse-boundary experiment with an unchanged parent and no-retrieval control."))


if __name__=="__main__":print(verify())
