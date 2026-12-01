"""Verify the reversible locator, native fidelity and the unchanged two-budget 24-task gate."""
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_gate_031 as original
from verify_system_retrieval_gate_034 import inspect as parent_parser
from verify_system_literal_gate_030 import literal_ids,native,MODEL,vocabulary
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037"
MARKER="\nSource locator"


def restore(prompt):
    if MARKER not in prompt:return prompt
    head,tail=prompt.rsplit("\nOptions:\n",1)
    # Each source attribute and locator is a generated single line. Source body lines are quoted.
    lines=head.split("\n");restored=[];index=0
    while index<len(lines):
        row=lines[index]
        if row.startswith("Source attributes: ") and index+1<len(lines) and lines[index+1].startswith("Source locator"):
            attrs=json.loads(row.removeprefix("Source attributes: "));loc=lines[index+1]
            assert "root" not in attrs and "scope" not in attrs
            prefix="Source locator (root = prefix + scope): "
            if loc.startswith(prefix):
                parsed=json.loads(loc[len(prefix):]);assert set(parsed)=={"prefix","scope"} and parsed["scope"]
                attrs.update(root=parsed["prefix"]+parsed["scope"],scope=parsed["scope"])
            else:
                assert loc.startswith("Source locator: ")
                parsed=json.loads(loc.removeprefix("Source locator: "));assert set(parsed)=={"root","scope"}
                assert not parsed["scope"] or not parsed["root"].endswith(parsed["scope"]);attrs.update(parsed)
            row="Source attributes: "+json.dumps(attrs,ensure_ascii=False,sort_keys=True).replace("<","\\u003c").replace(">","\\u003e")
            index+=1
        restored.append(row);index+=1
    return "\n".join(restored)+"\nOptions:\n"+tail


def inspect(v,prompt,doc,question,options):
    if v=="037":
        before=restore(prompt);layout=parent_parser("034",before,doc,question,options)
        return "source_locator" if before!=prompt else layout
    if v=="035":v="034"
    return parent_parser(v,prompt,doc,question,options)


def verify():
    end_path=AREA/"gate/end.json";end=read(end_path);plan=read(checked(end["registration"]))
    parent_pin=ref(OUT.parent/"remediation-035/gate/end.json");prior=read(checked(parent_pin))
    assert plan["candidate"]==end["candidate"]==ref(OUT.parent/"release-037/candidate/EAIEF-REF.zip")
    assert plan["parent_protocol"]==prior["registration"] and plan["sources"]==read(checked(prior["registration"]))["sources"]
    assert plan["seeds"]==list(original.SEEDS) and set(plan["arms"])==set(original.ARM)
    for field in ("driver","native_driver","source_execution","source_builder","development"):checked(plan[field])
    with MODEL.open("rb") as inp:weights=file_digest(inp,"sha256").hexdigest()
    assert weights==read(checked(plan["sources"]["fixed"]["parent"]))["model_sha256"]
    saved=original.inspect_prompt,original.native_tokens
    original.inspect_prompt,original.native_tokens=inspect,literal_ids
    try:regimes={m:original.regime(m,plan,end,version="037") for m in original.MODES}
    finally:original.inspect_prompt,original.native_tokens=saved
    vocab=vocabulary(MODEL);comparisons={};rows=[]
    for m in original.MODES:
        before=load(prior["regimes"][m]["rows"]);current=load(end["regimes"][m]["rows"])
        counts=Counter();assert set(current)==set(before)
        for k,(h,r,_,_) in current.items():
            old_h,old,_,_=before[k]
            assert all(r[n]==old[n] for n in ("options","evidence","operations","source_pins","source_length"))
            assert restore(r["prompt"])==old["prompt"]
            wire=native("literal",r,vocab);assert wire["exact"]
            body=r["receipt"]["body"];prior_body=old["receipt"]["body"]
            assert dict(body,prompt=None)==dict(prior_body,prompt=None)
            changed=old["prompt"]!=r["prompt"];same=old["delivery"]["response"]["content"]==r["delivery"]["response"]["content"]
            if not changed:assert body==prior_body and same
            if k[1]=="baseline":assert not changed
            counts.update(n=1,source=1,prompt=int(not changed),locator=int(changed),receipt_body=int(body==prior_body),decision=int(same),
                literal_utf8=int(wire["exact"]),sent=int(wire["sent"]),untruncated=int(not r["delivery"]["response"]["truncated"]))
            rows.append(dict(mode=m,task=k[0],arm=k[1],seed=k[2],locator=changed,raw=h,parent_raw=old_h,wire=wire))
        comparisons[m]=counts
    return immutable(AREA/"review/overall-gate.json",dict(program=ref(Path(__file__).resolve()),grader=ref(Path(original.__file__)),
        parent_parser=ref(Path(__file__).with_name("verify_system_retrieval_gate_034.py")),sealed=ref(end_path),registration=end["registration"],
        candidate=plan["candidate"],semantic_parent=parent_pin,semantic_parent_agreement=comparisons,wire_observations=rows,
        model_sha256=weights,registered_at=plan["registered_at"],completed_at=end["finished"],margin=-.05,
        regimes=regimes,all_noninferior=all(r["noninferior"] for r in regimes.values()),
        scope="Observed 035-to-037 projection on the same source, original questions, arms, two budgets and frozen paired margin."))


if __name__=="__main__":print(verify())
