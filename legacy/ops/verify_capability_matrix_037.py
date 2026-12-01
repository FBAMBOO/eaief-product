"""Independently reconstruct the fourteen-arm 035/7B decision matrix, SQL material, native IDs and intervals."""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from hashlib import file_digest
import json
import math
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_original_quality_025 import load,score
from verify_system_retrieval_gate_031 import interval
from verify_system_retrieval_gate_034 import inspect
from verify_system_reuse import OUT,checked,digest,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/model-capability"
HERE=AREA/"matrix"


def design_review():
    protocol=ref(HERE/"protocol.json");p=read(checked(protocol))
    recipe=runpy.run_path(str(checked(p["source_builder"])))["packet"]
    meta=read(checked(p["dataset"]));counts={}
    for mode,sources in p["sources"].items():
        old=load(sources["control"]);parent=read(checked(sources["parent"]));scope={}
        with closing(sqlite3.connect(checked(parent["synthetic_sources"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for t,a,s in old:
                if (t,a) not in scope:
                    bits,pins,ops=recipe(db,t,meta[t]["prompt"],meta[t]["domains"],a)
                    full="\n".join(bits)
                    scope[t,a]=((full[:640] if mode=="fixed" else full) or "No retrieved records.",pins,ops,len(full))
                row=old[t,a,s][1]
                assert scope[t,a]==(row["evidence"][0]["text"],row["source_pins"],row["operations"],row["source_length"])
                assert row["receipt"]["body"]["seed"]==s and len(row["options"])==3
        assert len(scope)==336 and set(old)=={(t,a,s) for t in p["tasks"] for a in p["arms"] for s in p["seeds"]}
        counts[mode]=dict(source_recipes=len(scope),original_inputs=len(old),
                          previously_scheduled=sum(a in p["reused_arms"] for _,a,_ in old),
                          newly_scheduled=sum(a in p["fresh_arms"] for _,a,_ in old))
    return immutable(HERE/"design-review.json",dict(protocol=protocol,program=ref(Path(__file__).resolve()),counts=counts,
                     scope="Source preparation and input compatibility checked for every original key. No new model decisions in this check."))


def verify():
    ep=ref(HERE/"end.json")
    end=read(checked(ep));reg=read(checked(end["registration"]));plan=read(checked(reg["protocol"]))
    proof=read(checked(reg["qualification"]));model_ref=read(checked(plan["descriptor"]))
    assert proof["matrix_quality_admitted"] and proof["subject"]==plan["descriptor"]
    assert plan["candidate"]==model_ref["candidate"]==proof["package"] and len(plan["fresh_arms"])==12
    primary=read(checked(proof["original"]))
    model=Path(read(checked(model_ref["source"]))["cached"])
    with model.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==model_ref["assets"]["weights"]==primary["model_sha256"]
    vocab=vocabulary(model);recipe=runpy.run_path(str(checked(plan["source_builder"])))["packet"]
    metadata=read(checked(plan["dataset"]))
    @lru_cache(maxsize=2048)
    def ids_for(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",model,"--stdin","--ids","--no-bos","--no-escape"],
                          input=prompt.encode(),capture_output=True,check=True).stdout)
    regimes={}
    for mode,part in end["regimes"].items():
        parent=read(checked(plan["sources"][mode]["parent"]));manifest=read(checked(parent["population"]))
        assert manifest["variants"]==plan["arms"] and manifest["task_ids"]==plan["tasks"] and manifest["seeds"]==plan["seeds"]
        assert parent["cost_ceiling"]==plan["cost_ceiling"]==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
        arms,tasks,seeds=plan["arms"],plan["tasks"],plan["seeds"]
        book=read(checked(parent["preexisting_key"]));standard={q["id"]:q["expected"] for q in read(checked(parent["standard"]))["tasks"]}
        old=load(plan["sources"][mode]["control"]);reused=load(part["primary"]);new=load(part["fresh"])
        assert part["primary"]==primary["regimes"][mode]["evidence"] and not (new.keys() & reused.keys())
        cells={**new,**reused};assert set(cells)==set(old)=={(t,a,s) for t in tasks for a in arms for s in seeds}
        assert len(cells)==1008 and len(new)==864 and len(reused)==144
        source_rows={}
        with closing(sqlite3.connect(checked(parent["synthetic_sources"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for link in part["sources"]+part["primary_sources"]:
                for r in read(checked(link)):
                    t,a=r["task"],r["variant"];sql=[];db.set_trace_callback(sql.append)
                    text,pins,ops=recipe(db,t,metadata[t]["prompt"],metadata[t]["domains"],a)
                    db.set_trace_callback(None);full="\n".join(text)
                    rendered=(full[:640] if mode=="fixed" else full) or "No retrieved records."
                    assert len(sql)==r["sql_statements"] and bool(sql)==(a!="baseline")
                    assert all(stmt.lstrip().lower().startswith("select") for stmt in sql)
                    assert (len(full),pins,ops,digest(rendered.encode()))==(r["source_length"],r["source_pins"],r["operations"],r["delivered_text_sha256"])
                    assert (t,a) not in source_rows
                    source_rows[t,a]=rendered,pins,ops,len(full)
        assert len(source_rows)==336
        points={};per_arm=defaultdict(Counter);per_task=defaultdict(Counter);latency=defaultdict(list);receipts=[]
        for (t,a,s),(h,row,start,stop) in sorted(cells.items()):
            key=t,a,s
            old_h,prior,*_=old[key]
            assert row["parent_raw_sha256"]==old_h and row["options"]==prior["options"] and row["evidence"]==prior["evidence"]
            assert (row["evidence"][0]["text"],row["source_pins"],row["operations"],row["source_length"])==source_rows[t,a]
            assert row["evidence"][0]["approved"] and row["evidence"][0]["scope"]==t+"."+a
            question=metadata[t]["prompt"]+" Choose the outcome consistent with this request and the scoped records."
            inspect("034",row["prompt"],row["evidence"][0],question,row["options"])
            expected=book[t][str(s)];assert row["options"]["ABC".index(expected)]==standard[t]
            ids=ids_for(row["prompt"]);assert decode(ids,vocab)==row["prompt"].encode() and len(ids)==row["submitted_tokens"]
            label,ok,used,out=score(row,key,expected)
            if row["receipt"]:
                req=row["receipt"]["body"];sent=row["delivery"]["response"]
                assert req["prompt"]==ids and sent["prompt"]==row["prompt"] and Path(sent["model"]).samefile(model)
                assert all(req[k]==prior["receipt"]["body"][k] for k in ("temperature","seed","grammar","cache_prompt","n_predict","stop"))
            if key in new:assert reg["registered_at"]<=start<=stop<=end["finished"]
            else:assert stop<=reg["registered_at"]
            c=per_arm[a];c.update(sent=int(label is not None),refused=int(label is None),correct=int(ok),input_tokens=used,output_tokens=out)
            points[key]=int(ok);per_task[t][a]+=int(ok)
            latency[a].append((datetime.fromisoformat(stop)-datetime.fromisoformat(start)).total_seconds())
            receipts.append(dict(task=t,arm=a,seed=s,expected=expected,observed=label,correct=bool(ok),actual_sha256=h,
                                 origin="primary" if key in reused else "new"))
        contrasts={}
        for arm in arms:
            differences=[sum(points[t,"D_full",s]-points[t,arm,s] for s in seeds)/len(seeds) for t in tasks]
            lo,hi=interval(differences)
            contrasts[arm]=dict(mean=sum(differences)/len(tasks),ci95=[lo,hi],noninferior=lo>=-.05,superior=lo>0)
            times=sorted(latency[arm]);per_arm[arm].update(p50_ms=round(1000*times[math.ceil(len(times)*.5)-1]),
                                                       p95_ms=round(1000*times[math.ceil(len(times)*.95)-1]))
        assert contrasts["baseline"]["ci95"]==primary["regimes"][mode]["paired_ci95"]
        regimes[mode]=dict(scores=per_arm,per_task=per_task,matched_full_minus_other=contrasts,
                           receipts=receipts,frozen_truth=parent["preexisting_key"],parent_sources=parent["synthetic_sources"])
    return immutable(HERE/"independent-review.json",dict(program=ref(Path(__file__).resolve()),subject=plan["descriptor"],
        package=plan["candidate"],protocol=reg["protocol"],registration=end["registration"],sealed=ep,regimes=regimes,total=2016,
        reused=288,new=1728,scope="Full original task/arm/seed decision matrix on the isolated 7B weight. Subsequent business executions, distinct evaluation model, and F4 carry separate criteria."))


if __name__=="__main__":print(design_review() if sys.argv[1:]==["design"] else verify())
