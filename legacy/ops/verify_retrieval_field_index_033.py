"""Independently validate the optional legacy-field research against sources and sealed model observations."""
from contextlib import closing
from hashlib import file_digest,sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_retrieval_budget_031 import unpack
from verify_system_overall_gate_030 import MODEL,native_tokens
from verify_system_reuse import OUT,checked,ref,read
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-033/field-index-development"
ARGS={"exhibit":"finish","route":"terminus","archive":"medium","sound":"mode","garden":"medium","parcel":"seal"}
ANNOTATION="\nObserved fields [source line, JSON pointer, recorded value]: "


def leaves(source):
    indexed=[]
    def unique(pairs):
        obj=dict(pairs);assert len(obj)==len(pairs)
        return obj
    for number,line in enumerate(source.splitlines(),1):
        prefix,opening,rest=line.partition("{")
        if not opening:continue
        try:root=json.loads(opening+rest,object_pairs_hook=unique)
        except ValueError:continue
        if not isinstance(root,dict):continue
        stack=[(root,[])]
        while stack:
            obj,path=stack.pop()
            if isinstance(obj,(list,dict)):
                children=list(obj.items()) if isinstance(obj,dict) else list(enumerate(obj))
                stack.extend((value,path+[str(key)]) for key,value in reversed(children))
            else:
                pointer="".join("/"+part.replace("~","~0").replace("/","~1") for part in path)
                # Resolve the pointer back through the original object as a second provenance check.
                replay=root
                for part in pointer.split("/")[1:]:
                    segment=part.replace("~1","/").replace("~0","~")
                    replay=replay[int(segment) if isinstance(replay,list) else segment]
                assert replay==obj
                indexed.append([number,pointer,obj])
    return indexed


def coverage(declared):
    file=OUT.parent/"remediation-030/gate/end.json";seal=read(file);summary={}
    for mode,run in seal["regimes"].items():
        docs={}
        for db_file in run["rows"]:
            with closing(sqlite3.connect(checked(db_file).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,text in db.execute("select task,json_extract(raw,'$.evidence[0].text') from cells where variant='D_full'"):
                    assert docs.setdefault(task,text)==text
        assert len(docs)==24
        counts=[]
        for task,body in docs.items():
            index=leaves(body);n=len(index)
            assert declared[mode][task]==dict(chars=len(body),leaves=n,sha256=sha256(body.encode()).hexdigest())
            counts.append(n)
        assert set(docs)==set(declared[mode])
        summary[mode]=dict(documents=len(counts),with_fields=sum(n>0 for n in counts),total_fields=sum(counts))
    return ref(file),summary


def verify():
    result_file=AREA/"result.json";result=read(result_file);reg=read(checked(result["registration"]))
    with MODEL.open("rb") as model:assert file_digest(model,"sha256").hexdigest()==result["model"]
    assert checked(reg["program"]) and reg["candidate"]==ref(OUT.parent/"release-033/candidate/EAIEF-REF.zip")
    older,counts=coverage(read(checked(reg["source_coverage"])))
    items=read(checked(reg["dataset"]));qs={x["id"]:x for x in items}
    assert len(items)==len(qs)==54
    with ZipFile(checked(reg["candidate"])) as archive:
        member="src/eaief/context/choices.py";module={}
        exec(compile(archive.read(member),member,"exec"),module)
    scored={};arms=("ordinary","index");pointer_count=0
    for pin in result["raw"]:
        row=read(checked(pin));q=qs[row["id"]];arm=row["arm"];domain=q["domain"];state=q["state"];shift=int(q["id"][-1])
        assert arm in arms and q["key"]==ARGS[domain] and q["id"]==f"{domain}-{state}-{shift}"
        doc=q["doc"];source=doc["text"];last=source.splitlines()[-1]
        assert last.startswith("Register ")
        data=json.loads(last.removeprefix("Register "));released=data["released"]
        expected=released.get(ARGS[domain],"The released record does not specify the requested field.")
        assert q["expected"]==expected and expected in q["options"]
        opts=qs[f"{domain}-{state}-0"]["options"]
        assert q["options"]==opts[shift:]+opts[:shift] and (state==2)==(ARGS[domain] not in released)
        raw_doc=json.dumps(doc,sort_keys=True,separators=(",",":"))
        ordinary=module["choice_prompt"](q["question"],[raw_doc],q["options"])
        assert unpack(ordinary)==doc
        lines=ordinary.rsplit("\nOptions:\n",1)[1].split("<|im_end|>",1)[0].splitlines()
        assert [json.loads(x[3:]) for x in lines]==q["options"]
        prompt=row["prompt"]
        if arm=="index":
            index=leaves(source)
            addition=json.dumps(index,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c").replace(">","\\u003e")
            if ANNOTATION in prompt:
                observed,choices=prompt.rsplit("\nOptions:\n",1)
                kept,encoded=observed.rsplit(ANNOTATION,1)
                assert kept+"\nOptions:\n"+choices==ordinary
                assert encoded==addition and json.loads(encoded)==index and index
                pointer_count+=len(index)
            else:
                before,after=ordinary.rsplit("\nOptions:\n",1)
                assert not index or len(native_tokens(before+ANNOTATION+addition+"\nOptions:\n"+after))+2>1024
                assert prompt==ordinary
        else:assert prompt==ordinary
        token_ids=native_tokens(prompt);response=row["response"]
        assert reg["registered_at"]<=row["started"]<=row["ended"]
        assert row["body"]==dict(prompt=token_ids,n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        assert len(token_ids)+2<=1024 and response["tokens_evaluated"]==len(token_ids)
        assert Path(response["model"]).samefile(MODEL) and 0<response["tokens_predicted"]<=2
        choice=response["content"].strip();assert choice in ("A","B","C")
        key=domain,state,shift,arm;assert key not in scored
        scored[key]=int(not response["truncated"] and choice=="ABC"[q["options"].index(expected)])
    assert len(scored)==108
    total={arm:sum(v for k,v in scored.items() if k[-1]==arm) for arm in arms}
    missing={arm:sum(scored[d,2,r,arm] for d in ARGS for r in range(3)) for arm in arms}
    paired={arm:sum(scored[d,0,r,arm]*scored[d,1,r,arm] for d in ARGS for r in range(3)) for arm in arms}
    diff={d:sum(scored[d,s,r,"index"]-scored[d,s,r,"ordinary"] for s in range(3) for r in range(3))/9 for d in sorted(ARGS)}
    rng=Random(9246);draws=sorted(sum(rng.choices(list(diff.values()),k=6))/6 for _ in range(10000))
    ci=[draws[249],draws[9749]];criteria=dict(positive_lower_bound=ci[0]>0,reversal_pairs_improve=paired["index"]>paired["ordinary"],
                                            missing_errors_no_increase=missing["index"]>=missing["ordinary"])
    assert (total,missing,paired,ci,all(criteria.values()))==(result["totals"],result["missing_correct"],result["decisive_reversals"],result["domain_ci95"],result["eligible"])
    return immutable(AREA/"independent-review.json",dict(recalculator=ref(Path(__file__)),result=ref(result_file),registration=result["registration"],
        archive=reg["candidate"],source_corpus=older,coverage=counts,native_observations=len(scored),verified_pointer_entries=pointer_count,
        totals=total,missing_correct_of_18=missing,missing_errors_of_18={arm:18-missing[arm] for arm in arms},
        decisive_pairs_of_18=paired,domain_differences=diff,domain_ci95=ci,criteria=criteria,eligible=all(criteria.values()),
        scope="Development qualification on six independent domains. Measured coverage counts complete JSON object fields within the text; it does not establish a business claim."))


if __name__=="__main__":print(verify())
