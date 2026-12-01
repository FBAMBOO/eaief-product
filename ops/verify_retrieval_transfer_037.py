"""Audit sealed receiver rows and independently derive the business answer from the current record."""
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest,sha256
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as scoring
from seal_retrieval_transfer_037 import location
from verify_system_budget_seal_029 import MODEL,TOKENIZER
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_retrieval_gate_034 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def solve(question,source,options):
    entity=re.search(r"\bref-[a-f0-9]{8}\b",question)[0]
    field=re.search(r"use its confirmed (\w+)\.",question)[1]
    # Only a confirmed observation for this exact entity is binding. A draft may conflict.
    values=re.findall(r"Confirmed "+entity+r": "+field+r"=(\w+)\.",question+"\n"+source)
    assert len(values)<=1
    actions=re.findall(r"'([^']+)'",question)
    assert len(actions)==2 and set(actions)<set(options)
    if not values or values[0]=="pending":
        return next(v for v in options if v not in actions)
    limit=re.search(r"(\d+) or below",question)
    if limit:
        return actions[int(int(values[0])>int(limit[1]))]
    labels=re.findall(r"For (\w+), (?:the procedure|it) is",question)
    assert len(labels)==2 and values[0] in labels
    return actions[labels.index(values[0])]


def audit(track,versions,inspect_prompt,program):
    panel,key,aad=location(track)
    points={};costs={};summaries={};registrations={};fidelity={}
    release_times=[];commit=ref(panel/"commitment.json")
    for version in versions:
        folder=panel.parent/("blind-native-"+version+("-retry" if track=="rendering" and version=="035" else ""))
        seal=ref(folder/"end.json");end=read(checked(seal));reg=read(checked(end["registration"]))
        plan=read(checked(reg["commitment"]))
        assert reg["commitment"]==commit and reg["track"]==track and plan["model_sha256"]==reg["weights"]
        assert reg["public"]==plan["public"] and plan["registered_at"]<=reg["registered_at"]
        checks=["worker","runner","worker_origin"]
        if track=="model-capability": checks+=["supply","descriptor","model_adapter"]
        if version!="035":checks+=["impact"]
        for label in checks:checked(reg[label])
        weight=Path(read(checked(reg["supply"]))["cached"]) if "supply" in reg else MODEL
        with weight.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==reg["weights"]
        assert (reg["candidates"][version]==plan["anchor_package"] if version=="035"
                else read(checked(reg["impact"]))["candidate"]==reg["candidates"][version])
        questions={q["id"]:q for q in read(checked(reg["public"]))}
        assert len(questions)==24
        with closing(sqlite3.connect(checked(reg["source"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert dict(db.execute("select id,body from records"))=={k:q["record"] for k,q in questions.items()}
        @lru_cache(maxsize=400)
        def ids(prompt):
            raw=subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],
                               input=prompt.encode(),capture_output=True,check=True)
            return json.loads(raw.stdout)
        prev=scoring.native_tokens,scoring.inspect_prompt,scoring.MODEL
        scoring.native_tokens,scoring.inspect_prompt,scoring.MODEL=ids,inspect_prompt,weight
        try:
            points[version],costs[version]=scoring.audit_raw(folder,version,reg,end,questions,288)
        finally:
            scoring.native_tokens,scoring.inspect_prompt,scoring.MODEL=prev
        vocab=vocabulary(weight);n=0;sent=0
        bundle=read(checked(end["versions"][version]))
        for dbref in bundle["raw"]:
            with closing(sqlite3.connect(checked(dbref).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for raw,h in db.execute("select raw,sha256 from cells"):
                    assert sha256(raw).hexdigest()==h
                    r=json.loads(raw);prompt=r["prompt"]
                    assert decode(ids(prompt),vocab)==prompt.encode()
                    if r["delivery"]:
                        assert r["delivery"]["response"]["prompt"]==prompt
                        sent+=1
                    n+=1
        assert n==288 and sent==costs[version]["sent"]
        fidelity[version]=dict(exact_input_utf8=n,sent=sent,withdrawals_without_new_send=n)
        release_times.append(end["sealed_at"]);summaries[version]=seal;registrations[version]=end["registration"]
    verified=panel.parent/"review";verified.mkdir(parents=True,exist_ok=True)
    closed=immutable(verified/"blind-sealed-runs.json",dict(sealed_at=max(release_times),runs=summaries,commitment=commit))
    gold,released=scoring.reopen_gold(panel,key,aad,{"commitment":commit},closed)
    old=scoring.solve;scoring.solve=solve
    try:
        scores,comparisons,items=scoring.summarize(versions,questions,gold,points)
    finally:scoring.solve=old
    if len(versions)==1:
        for entry in comparisons.values():del entry["contrasts"]["full_vs_prior"]
    return immutable(verified/"blind-fresh.json",dict(program=ref(program),track=track,registrations=registrations,
        commitment=commit,observations=summaries,oracle_release=released,versions=versions,weights=plan["model_sha256"],
        scores=scores,comparisons=comparisons,items=items,costs=costs,fidelity=fidelity,
        all_noninferior=all(entry["contrasts"][versions[-1]+"_retrieval"]["noninferior"] for entry in comparisons.values()),
        scope="Fresh business transfer, six clusters and both budgets. Native receipts and independent factual scoring, separate from the original business gate."))


def verify(track):
    if track=="rendering":
        from verify_system_retrieval_gate_037 import inspect as parse
        return audit(track,["035","037"],parse,Path(__file__).resolve())
    return audit(track,["035"],lambda version,prompt,doc,q,opts:inspect("034",prompt,doc,q,opts),Path(__file__).resolve())


if __name__=="__main__":print(verify(sys.argv[1]))
