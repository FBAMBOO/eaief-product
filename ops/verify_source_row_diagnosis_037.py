"""Recover every line intervention and compare it with the actual, matched 035 business result."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_original_quality_025 import load
from verify_system_literal_gate_030 import MODEL,vocabulary,decode
from verify_system_reuse import OUT,read,checked,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/source-row-diagnosis"


def parts(prompt):
    head,material=prompt.split("Authorized records:\nSource text:\n")
    body,tail=material.split("\nSource attributes: ")
    rows=body.splitlines();assert all(x.startswith("| ") for x in rows)
    return head,[s[2:] for s in rows],tail


def verify():
    end=read(AREA/"end.json");reg=read(checked(end["registration"]));old=read(checked(reg["gate"]))
    assert reg["candidate"]==old["candidate"] and reg["weights"]==old["model_sha256"]
    expected={};all_cases={}
    for mode,panel in old["regimes"].items():
        native=load(panel["evidence"]);base={(r["task"],r["seed"]):r for r in panel["keys"] if r["arm"]=="baseline"}
        for r in panel["keys"]:
            t,s=r["task"],r["seed"];origin=base[t,s]
            if r["arm"]=="D_full" and not r["correct"] and origin["correct"]:
                expected[mode,t,s]=(r,origin,native[t,"D_full",s][1])
    assert len(expected)==8 and set(tuple(k) for k in reg["keys"])==set(expected)
    vocab=vocabulary(MODEL);calls=0;usage=Counter();observations=defaultdict(dict)
    with closing(sqlite3.connect(checked(end["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        for mode,t,s,cond,start,endtime,blob,digest in db.execute("select * from observations"):
            assert reg["registered_at"]<=start<=endtime<=end["finished"] and sha256(blob).hexdigest()==digest
            r,origin,full=expected[mode,t,s];z=json.loads(blob);before,lines,after=parts(full["prompt"])
            original=full["receipt"]["body"];observed=z["body"];response=z["response"];ids=observed["prompt"]
            first,partial,last=parts(z["prompt"]);assert (first,last)==(before,after) and z["original_raw"]==r["raw"]
            selected=set(z["included_source_lines"]);n=len(lines);all_indices=set(range(1,n+1))
            if cond=="full":target=all_indices;assert observed==original
            elif cond=="empty":target=set()
            else:
                kind,label=cond.split("/");target=set()
                if label.startswith("row-"):target={int(label[4:])}
                else:
                    for number,row in enumerate(lines,1):
                        match=re.match(r"^(CASE-\d{2}) ",row)
                        group=match[1] if match else "provenance_notes" if row.startswith(("Coverage:","Session history:")) else "unprefixed"
                        if group==label:target.add(number)
                    assert len(target)>1
                assert kind in ("only","drop")
                if kind=="drop":target=all_indices-target
            assert selected==target and sorted(selected)==z["included_source_lines"] and partial==([lines[i-1] for i in sorted(target)] if target else ["No retrieved records."])
            assert decode(ids,vocab)==z["prompt"].encode() and response["prompt"]==z["prompt"]
            assert len(ids)==response["tokens_evaluated"] and len(ids)+observed["n_predict"]<=1024
            assert dict(observed,prompt=None)==dict(original,prompt=None)
            wire=json.dumps(observed,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()
            assert sha256(wire).hexdigest()==z["wire_sha256"] and not response["truncated"] and Path(response["model"]).samefile(MODEL)
            actual=response["content"].strip(); assert actual in ("A","B","C") and 0<response["tokens_predicted"]<=2
            if cond=="full":assert actual==r["actual"]
            observations[mode,t,s][cond]=dict(actual=actual,correct=actual==r["expected"],tokens=len(ids),raw_sha256=digest)
            calls+=1;usage.update(input_tokens=len(ids),output_tokens=response["tokens_predicted"])
    assert calls==reg["planned"]
    outcome=[]
    for key,(r,origin,full) in expected.items():
        mode,t,s=key; obs=observations[key];lines=parts(full["prompt"])[1]
        assert {"empty","full"}|{f"{a}/row-{i}" for a in ("drop","only") for i in range(1,len(lines)+1)}<=set(obs)
        singles=[];groups=[]
        for label in sorted(k[5:] for k in obs if k.startswith("only/")):
            one=obs["only/"+label];drop=obs["drop/"+label]
            detail=dict(label=label,alone=one["actual"],without=drop["actual"],alone_correct=one["correct"],removal_repairs=drop["correct"])
            if label.startswith("row-"):
                detail["text"]=lines[int(label[4:])-1];singles.append(detail)
            else:groups.append(detail)
        outcome.append(dict(mode=mode,task=t,seed=s,gold=r["expected"],baseline=origin["actual"],original_full=r["actual"],
            empty_with_full_attributes=obs["empty"]["actual"],native_conditions=obs,source_lines=singles,groups=groups,
            individual_removals_that_repair=[item["label"] for item in singles if item["removal_repairs"]],
            individual_rows_that_introduce_error=[item["label"] for item in singles if obs["empty"]["correct"] and not item["alone_correct"]]))
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),sealed=ref(AREA/"end.json"),registration=end["registration"],
        candidate=reg["candidate"],frozen_gate=reg["gate"],calls=calls,usage=usage,keys=outcome,
        scope="Observed changes under row inclusion or removal on exactly eight selected harms. A single-row effect is conditional on question, other rows, presentation and original seed. General efficacy requires the full gate."))


if __name__=="__main__":print(verify())
