"""Check each 7B ablation directly against the original sources, messages, native token IDs and held controls."""
from collections import Counter
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_original_quality_025 import load
from verify_system_policy_seal import wire
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/model-capability/attribution"


def blocks(prompt):
    head,rest=prompt.split("Authorized records:\nSource text:\n")
    material,rest=rest.split("\nSource attributes: ")
    attributes,choices=rest.split("\nOptions:\n")
    return head,material.splitlines(),json.loads(attributes),choices


def verify():
    ep=AREA/"end.json"
    end=read(ep);selected=read(checked(end["protocol"]));plan=read(checked(selected["registration"]))
    grade=read(checked(selected["grade"]));primary=read(checked(grade["raw"]))
    assert selected["registration"]==ref(AREA/"registration.json") and grade["registration"]==plan["primary_protocol"]
    assert plan["registered_at"]<primary["finished"]
    assert selected["blind_native_seal"]==ref(AREA.parent/"blind-native-035/end.json")
    blind=read(checked(selected["blind_native_seal"]))
    blind_plan=read(checked(blind["registration"]))
    assert blind_plan["weights"]==grade["model_sha256"] and blind_plan["n"]==288 and blind_plan["slots"]==1
    blind_group=read(checked(blind["versions"]["035"]))
    assert blind_group["candidate"]==grade["candidate"] and len(blind_group["raw"])==3
    for db in blind_group["raw"]:checked(db)
    assert primary["finished"]<=blind_group["started"]<=blind_group["ended"]<=blind["sealed_at"]
    model=Path(read(checked(grade["source"]))["cached"]);vocab=vocabulary(model)
    @lru_cache(maxsize=1024)
    def token_ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],
            input=prompt.encode(),capture_output=True,check=True).stdout)
    records={};kind={};truth={};orders={};wanted=set()
    for mode,group in grade["regimes"].items():
        cells=load(group["evidence"]);keys={(r["task"],r["arm"],r["seed"]):r for r in group["keys"]}
        for task,seed in {(t,s) for t,_,s in keys}:
            full_key=task,"D_full",seed;base_key=task,"baseline",seed
            full,base=(keys[k] for k in (full_key,base_key))
            if full["correct"]==base["correct"]:continue
            k=mode,task,seed
            records[k]=(cells[base_key][1],cells[full_key][1])
            kind[k]="gain" if full["correct"] else "harm"
            truth[k]=full["expected"]
            orders[k]=[dict(seed=other,expected=keys[task,"D_full",other]["expected"],full=keys[task,"D_full",other]["actual"],
                            baseline=keys[task,"baseline",other]["actual"]) for other in (42,43,44)]
            wanted.update((*k,n) for n in plan["fixed_conditions"])
            _,rows,_,_=blocks(cells[full_key][1]["prompt"])
            groups={re.findall(r"^\| (CASE-\d{2})\b",r)[0] if re.match(r"^\| CASE-\d{2}\b",r) else "unprefixed" for r in rows[2:]}
            if len(groups)>1:wanted.update((*k,"omit_"+g) for g in groups)
    assert {tuple(r) for r in selected["keys"]}==wanted
    seen=set();answers={k:{} for k in records};counts=Counter()
    with closing(sqlite3.connect(checked(end["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        for m,t,s,c,started,finished,b,h in db.execute("SELECT * FROM observations"):
            k=m,t,s;ident=(*k,c);assert ident in wanted and ident not in seen and digest(b)==h
            assert blind["sealed_at"]<=started<=finished<=end["finished"]
            seen.add(ident);r=json.loads(b);prompt=r["prompt"];base,full=records[k]
            anchor=base if c=="baseline_original" else full
            if c.endswith("_original"):
                assert prompt==anchor["prompt"] and r["body"]==anchor["receipt"]["body"]
            else:
                head,lines,attrs,tail=blocks(prompt);oh,ol,oa,ot=blocks(full["prompt"])
                assert (head,tail)==(oh,ot)
                if c=="full_baseline_attributes":
                    assert attrs==dict(oa,**{f:base["evidence"][0][f] for f in ("scope","root")}) and lines==ol
                else:
                    assert attrs==oa
                    if c=="empty_full_attributes":assert lines==["| No retrieved records."]
                    elif c=="business_only":assert lines==ol[2:]
                    elif c=="session_only":assert lines==ol[:2]
                    else:
                        assert c.startswith("omit_");label=c.removeprefix("omit_")
                        domain=lambda line:re.match(r"^\| (CASE-\d\d)\b",line)
                        assert lines==ol[:2]+[r for r in ol[2:] if (domain(r)[1] if domain(r) else "unprefixed")!=label]
            response=r["response"];body=r["body"];ids=token_ids(prompt)
            assert decode(ids,vocab)==prompt.encode() and response["prompt"]==prompt and body["prompt"]==ids
            assert r["body_sha256"]==digest(wire(body)) and Path(response["model"]).samefile(model)
            assert dict(body,prompt=None)==dict(anchor["receipt"]["body"],prompt=None)
            assert len(ids)==response["tokens_evaluated"] and len(ids)+body["n_predict"]<=1024 and 0<response["tokens_predicted"]<=2
            letter=response["content"].strip();assert not response["truncated"] and letter in "ABC" and len(letter)==1
            if c.endswith("_original"):assert letter==anchor["delivery"]["response"]["content"].strip()
            answers[k][c]=dict(letter=letter,correct=letter==truth[k],tokens=len(ids),raw=h)
            counts.update(eos=int(response["stop_type"]=="eos"),sent=1)
    assert seen==wanted
    details=[];effects={}
    for k in sorted(answers):
        a=answers[k];base,full=records[k];m,t,s=k
        for c,answer in a.items():
            segment=effects.setdefault(m+"/"+kind[k]+"/"+c,Counter())
            segment.update(n=1,changed_from_full=int(answer["letter"]!=a["full_original"]["letter"]),correct=int(answer["correct"]))
        contrasts=[("empty_full_attributes","baseline_original"),("session_only","empty_full_attributes"),
                   ("business_only","empty_full_attributes"),("full_original","session_only"),
                   ("full_original","business_only"),("full_baseline_attributes","full_original")]
        contrasts.extend((c,"full_original") for c in sorted(a) if c.startswith("omit_"))
        paired_changes=[dict(treatment=left,comparison=right,letter_changed=a[left]["letter"]!=a[right]["letter"],
                             correctness_change=int(a[left]["correct"])-int(a[right]["correct"])) for left,right in contrasts]
        details.append(dict(mode=m,task=t,seed=s,direction=kind[k],gold=truth[k],original_positions=orders[k],options=full["options"],contrasts=paired_changes,
            full_source=full["evidence"][0]["text"],source_operations=full["operations"],interventions=a))
    return immutable(AREA/"independent-review.json",dict(program=ref(Path(__file__).resolve()),primary=selected["grade"],
        registered=selected["registration"],sealed=ref(ep),raw=end["raw"],model=grade["model_sha256"],
        discordances=len(details),native_calls=len(seen),counts=counts,effects=effects,items=details,
        scope="Every 7B discordance in both budgets. Letter changes are conditional on these selected synthetic cases."))


if __name__=="__main__":
    print(verify())
