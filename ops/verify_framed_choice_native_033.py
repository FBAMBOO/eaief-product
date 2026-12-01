"""Reopen the sealed native executions, original inputs, reversible frames and observed withdrawals."""
from collections import Counter,defaultdict
from pathlib import Path
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study_dictionary_choice_033 as second
import study_framed_choice_033 as first
from verify_system_native_render_bytes import decode,vocabulary
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def verify(version):
    area=second.FIRST
    if version=="dictionary":area=second.AREA
    else:assert version=="frame"
    dest=area/"native";fin=dest/"end.json";end=read(fin);plan=read(checked(end["registration"]))
    cap=read(checked(plan["capacity"]));research=read(checked(plan["study"]));obs=read(checked(end["raw"]))
    assert plan["candidate"]==obs["candidate"]==cap["candidate"] and checked(plan["candidate"])
    public={(x["group"],*x["key"]):x for x in read(checked(plan["public"]))}
    historic={}
    for g,k,h,q,docs,opts,n,_,rcpt in first.census.inputs():
        if not g.startswith("original_"):historic[g,*k]=(h,q,docs,opts,n,rcpt)
    controls={q["id"]:q for q in read(checked(research["new_overflow"]))}
    assert len(historic)==39 and len(public)==41
    vocabulary_data=vocabulary(first.census.MODEL)
    groups=defaultdict(Counter);rows=[];keys=set();single=False;overflow=False
    evidence={(x["group"],*x["key"]):x for x in cap["rows"]}
    original_count=0
    for src in read(checked(cap["prior_six"]))["rows"]:
        if src["group"].startswith("original_"):
            route=evidence[src["group"],*src["key"]]["new_route"]
            assert src["layouts"][route]==src["actual_preexisting_prompt"]
            assert src["measurements"][route]["literal"]["ids_sha256"]==src["actual_preexisting_tokens"]
            original_count+=1
    assert original_count==288
    with ZipFile(checked(plan["candidate"])) as z:
        renderer={};exec(compile(z.read(first.EXTRA),first.EXTRA,"exec"),renderer)
    for row in obs["observations"]:
        g=row["group"];key=g,*row["key"];q=public[key];assert key not in keys;keys.add(key)
        grant=row["grant"];render=row["rendering"];s=groups[g];s["cases"]+=1
        before,after=row["initial"],row["withdrawn"];sent=bool(before["receiver"])
        assert not after["native"] and not after["receiver"] and after["error_type"]=="PermissionError"
        s["withdrawn_refused"]+=1
        assert plan["registered_at"]<=row["started"]<=row["finished"]<=end["finished"]
        assert grant["choice_options"]==q["options"] and grant["token_budget"]==q["available"]+2 and grant["output_cap"]==2
        assert grant["model_options"]==dict(seed=q["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"])
        projected={k:row["documents"][0][k] for k in first.census.FIELDS}
        assert len(row["documents"])==1 and projected==q["record"]
        if g!="new":
            h,question,docs,opts,n,receipt=historic[key]
            assert (h,question,opts,n)==(q["origin"],q["question"],q["options"],q["available"])
            assert projected=={k:docs[0][k] for k in first.census.FIELDS}
            assert evidence[key]["new_route"]==(render["layout"] if sent else None)
            s["prior_sent"]+=bool(receipt);s["restored_over_six"]+=int(sent and bool(receipt) and not evidence[key]["old_literal_layouts"])
            s["historical_loss"]+=int(not sent and bool(receipt));s["newly_admitted"]+=int(sent and not receipt)
        else:
            cf=controls[q["key"][0]];assert cf["text"]==projected["text"] and cf["question"]==q["question"] and cf["options"]==q["options"]
        prompt=row["prompt"];raw=prompt.encode()
        _,_,total,ids_sha,compressed=first.census.measure(("copy",prompt,"literal"))
        ids=json.loads(first.census.zlib.decompress(compressed))
        assert decode(ids,vocabulary_data)==raw and total==row["input_tokens"] and sent==(total<=q["available"])
        if render["layout"]=="framed":
            records=[first.census.wire(projected).decode()]
            unpack=second.unpack if version=="dictionary" else first.unpack
            assert unpack(prompt)==(records,q["question"],q["options"])
            assert renderer["framed_prompt"](q["question"],records,q["options"])==prompt
            assert all(x>q["available"] for k,x in render.items() if k.endswith("_tokens") and k!="framed_tokens" and isinstance(x,int))
            s["frame_dispatches"]+=1
        if sent:
            [receipt]=before["receiver"];[post]=before["native"];delivery=before["delivery"];resp=delivery["response"]
            assert receipt["body"]==dict(prompt=ids,cache_prompt=False,n_predict=2,**grant["model_options"])
            assert first.census.digest(first.census.wire(receipt["body"]))==post["sha256"]==delivery["body_sha256"]==receipt["sha256"]
            assert resp["prompt"]==prompt and resp["tokens_evaluated"]==total==delivery["input_tokens"]
            assert Path(resp["model"]).samefile(first.census.MODEL) and not resp["truncated"]
            assert 0<resp["tokens_predicted"]<=2 and resp["content"].strip() in list("ABC")
            s["sent"]+=1
        else:
            assert not before["receiver"] and not before["native"] and before["error_type"]=="ValueError"
            assert before["error"]=="Context exceeds the authorized token budget"
            assert all(x>q["available"] for k,x in render.items() if k.endswith("_tokens") and isinstance(x,int))
            s["refused"]+=1
        if q["key"]==["new-single-line"]:single=sent and render["layout"]=="framed"
        if q["key"]==["new-genuine-overflow"]:overflow=not sent
        rows.append(dict(group=g,key=q["key"],origin=q["origin"],tokens=total,native_ids_sha256=ids_sha,
                         prompt_sha256=first.census.digest(raw),selected_layout=render["layout"],sent=sent,withdrawal_blocked=True))
    assert len(keys)==41 and keys==public.keys()
    eligible=cap["admission_recovery_criterion_met"] and single and overflow and not any(s["historical_loss"] for s in groups.values())
    return immutable(area/"qualification.json",dict(verifier=ref(Path(__file__)),capacity=plan["capacity"],study=plan["study"],native=ref(fin),
        candidate=plan["candidate"],material=plan["public"],scope="Development qualification only. Actual grants, actual response bytes and zero unauthorized sends are checked on all 39 historical and two new native cases.",
        native_keys=41,ordinary_gate_unchanged_input_keys=original_count,capacity_criterion=cap["admission_recovery_criterion_met"],
        literal_byte_replay=41,single_line_fallback=single,new_true_overflow_refused=overflow,groups=groups,rows=rows,
        eligible_for_independent_holdout=eligible))


if __name__=="__main__":print(verify(sys.argv[1]))
