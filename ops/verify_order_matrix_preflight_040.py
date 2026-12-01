"""Recompute the 036/7B source packet, scope, option order, decoded bytes and budget for each matrix key."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest,sha256
import json
from pathlib import Path
import runpy
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_native_render_bytes import vocabulary,decode
from verify_system_retrieval_gate_036 import inspect
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

HERE=OUT.parent/"remediation-040/order-capability/matrix"
SELF=Path(__file__).resolve()


def verify():
    end=ref(HERE/"preflight/end.json");closed=read(checked(end))
    reg=closed["registration"];plan=read(checked(reg))
    assert reg==ref(HERE/"protocol.json") and plan["candidate"]==ref(OUT.parent/"release-036/candidate/EAIEF-REF.zip")
    checked(plan["driver"]);old=read(checked(plan["prior_matrix"]));old_design=read(checked(plan["prior_design_replay"]))
    assert old_design["protocol"]==plan["prior_matrix"] and old["sources"]==plan["sources"] and old["candidate"]!=plan["candidate"]
    subject=read(checked(plan["descriptor"]));prior_sub=read(checked(subject["previous_descriptor"]))
    assert plan["candidate"]==subject["candidate"] and old["descriptor"]==subject["previous_descriptor"]
    assert subject["assets"]==prior_sub["assets"] and subject["source"]==prior_sub["source"]
    weight=Path(read(checked(subject["source"]))["cached"])
    with weight.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==subject["assets"]["weights"]
    with ZipFile(checked(plan["candidate"])) as package:
        assert all(sha256(package.read(name)).hexdigest()==pin for name,pin in plan["members"].items())
    assert subject["native_host_member"]==plan["members"]["tests/context/native_model.py"]
    assert plan["cost_ceiling"]==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
    vocab=vocabulary(weight)
    builder=runpy.run_path(str(checked(plan["source_builder"])))["packet"]
    meta=read(checked(plan["dataset"]))
    population={(t,a,s) for t in plan["tasks"] for a in plan["arms"] for s in plan["seeds"]}
    assert len(population)==1008 and len(plan["fresh_arms"])==12 and set(plan["reused_arms"])=={"baseline","D_full"}
    keys={};statistics={};retokenized={}
    for mode in ("fixed","free"):
        witness=ref(HERE/"native-token-review"/(mode+".json"));native=read(checked(witness))
        assert native["program"]==ref(SELF.with_name("retokenize_order_matrix_040.py")) and native["protocol"]==reg
        assert native["subject"]==plan["descriptor"] and native["model"]==subject["assets"]["weights"]
        assert native["source_lanes"]==[ref(HERE/"preflight"/mode/f"lane-{n}.json") for n in range(3)]
        supplies=read(checked(native["qualified_supply"]))["llama"]["exe_files"]
        assert native["binary_sha256"]=={f["path"]:f["sha256"] for f in supplies}[native["native_tokenizer"]]
        retokenized[mode]=witness;present=set()
        parent=read(checked(plan["sources"][mode]["parent"]))
        source=checked(parent["synthetic_sources"])
        manifest=read(checked(parent["population"]))
        assert {k:manifest[k] for k in ("task_ids","variants","seeds")}==dict(task_ids=plan["tasks"],variants=plan["arms"],seeds=plan["seeds"])
        old_cells=load(plan["sources"][mode]["control"])
        assert set(old_cells)==population
        rows={};recipes={};counts=Counter();lengths=[];layouts=Counter()
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for lane in range(3):
                file=ref(HERE/"preflight"/mode/f"lane-{lane}.json")
                assert file in closed["lanes"]
                raw=read(checked(file))
                assert (raw["protocol"],raw["regime"],raw["lane"],raw["receiver_count"])==(reg,mode,lane,0)
                for r in raw["recipes"]:
                    t,a=r["task"],r["arm"]
                    assert (t,a) not in recipes
                    statements=[];db.set_trace_callback(statements.append)
                    bits,pins,ops=builder(db,t,meta[t]["prompt"],meta[t]["domains"],a)
                    db.set_trace_callback(None);text="\n".join(bits)
                    assert r["statements"]==statements and all(s.strip().lower().startswith("select") for s in statements)
                    assert r["source_pins"]==pins and r["operations"]==ops and len(text)==r["source_length"] and bool(statements)==(a!="baseline")
                    recipes[t,a]=((text[:640] if mode=="fixed" else text) or "No retrieved records.",pins,ops,len(text))
                    counts["source_selects"]+=len(statements)
                for r in raw["keys"]:
                    t,a,s=r["task"],r["arm"],r["seed"];key=t,a,s
                    assert key not in rows and sha256((t+"."+a).encode()).digest()[0]%3==lane
                    digest,prior,*_=old_cells[key]
                    assert r["prior_input"]==digest and r["options"]==prior["options"] and r["evidence"]==prior["evidence"][0]
                    doc=r["evidence"]
                    assert doc["approved"] and doc["scope"]==t+"."+a and doc["source_sha256"]==doc["evidence_ref"]["id"]
                    assert (doc["text"],prior["source_pins"],prior["operations"],prior["source_length"])==recipes[t,a]
                    assert len(set(r["options"]))==3 and r["context_revision"]==s-41
                    controls=prior["receipt"]["body"]
                    assert (controls["seed"],controls["temperature"],controls["stop"],controls["grammar"],controls["cache_prompt"],controls["n_predict"])==(
                        s,0,["\n"],"root ::= [ABC]",False,2)
                    question=meta[t]["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                    inspect("036",r["prompt"],doc,question,r["options"])
                    ids=r["native_ids"];count=len(ids)
                    assert decode(ids,vocab)==r["prompt"].encode("utf8") and count==r["input_tokens"] and r["fits"]==(count+2<=1024)
                    tag=sha256(r["prompt"].encode("utf8")).hexdigest();present.add(tag)
                    assert native["tokens"][tag]==dict(count=count,ids_sha256=sha256(json.dumps(ids,separators=(",",":")).encode()).hexdigest())
                    counts["within_budget" if r["fits"] else "would_refuse"]+=1
                    counts["reuse_only_from_same_subject" if a in plan["reused_arms"] else "needs_new_decision"]+=1
                    layouts[r["rendering"]["layout"]]+=1;lengths.append(count)
                    rows[key]=r["fits"]
        assert present==set(native["tokens"]) and len(present)==native["distinct_prompts"]
        assert set(rows)==population and len(recipes)==336 and counts["reuse_only_from_same_subject"]==144 and counts["needs_new_decision"]==864
        statistics[mode]=dict(counts,keys=len(rows),source_recipes=len(recipes),layout=layouts,minimum_tokens=min(lengths),maximum_tokens=max(lengths))
        keys[mode]=set(rows)
    assert keys["fixed"]==keys["free"] and len(closed["lanes"])==6
    return immutable(HERE/"design-review.json",dict(program=ref(SELF),protocol=reg,preflight=end,subject=plan["descriptor"],
        candidate=plan["candidate"],model_sha256=subject["assets"]["weights"],counts=statistics,keys=2016,
        language_model_calls=0,business_effects=0,quality_status="NOT_SCORED",source_inputs=closed["lanes"],independent_tokenizer_runs=retokenized,
        scope="Actual ContextService preparation and reopen using the 036 signed package, original read-only synthetic sources, original options and a 7B tokenizer. No inference or operations underlying the specialist benchmark were performed."))


if __name__=="__main__":print(verify())
