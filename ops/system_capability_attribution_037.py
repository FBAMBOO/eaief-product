"""Replay all 7B discordances with controlled substitutions of original synthetic source material."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import AREA,DESCRIPTOR,ZIP,bind_host,freeze,read,trial
from verify_system_original_quality_025 import load
from verify_system_policy_seal import wire
from verify_system_reuse import checked,ref
from verify_system_root_causes_025 import immutable

HERE=AREA/"attribution"
NAMES=("baseline_original","full_original","empty_full_attributes","session_only","business_only","full_baseline_attributes")


def register():
    HERE.mkdir(parents=True,exist_ok=True)
    path=HERE/"registration.json"
    return immutable(path,dict(program=ref(Path(__file__).resolve()),registered_at=read(path)["registered_at"] if path.exists() else trial.stamp(),
        candidate=ref(ZIP),model_descriptor=ref(DESCRIPTOR),primary_protocol=ref(AREA/"gate/registration.json"),
        selection="All and only 7B original task/seed pairs in which the full and no-retrieval arms differ in correctness, in both budgets. Include losses and gains.",
        fixed_conditions=NAMES,additional="For each distinct CASE-nn or unprefixed group of business rows, omit just this group if another business group remains. Keep session, other rows, full attributes, question, options and instruction fixed. Record exact UTF-8 and native token IDs.",
        interpretation="Use matched native A/B/C choices to identify source body, session versus operational business material, and scope/root labels that change decisions conditional on their full envelope. An omitted business group can also remove decision-relevant evidence. Include both positive and adverse effects. Diagnostic only; no task exclusions or qualification credit.",
        sequencing="After sealing both original 7B results and independent 7B fresh blind native calls, run one staged 035/7B receiver with the same bounded 1024/2 resource profile."))


def treatments(base,full):
    header,material=full["prompt"].split("Authorized records:\nSource text:\n",1)
    rows,rest=material.split("\nSource attributes: ",1)
    attributes,tail=rest.split("\nOptions:\n",1)
    lines=rows.split("\n")
    assert len(lines)>2 and lines[0].startswith("| Session history:") and lines[1].startswith("| Coverage:")
    assert all(x.startswith("| ") for x in lines)
    meta=json.loads(attributes)
    [base_doc]=base["evidence"]
    alt=dict(meta,scope=base_doc["scope"],root=base_doc["root"])
    fmt=lambda text,attrs: header+"Authorized records:\nSource text:\n"+text+"\nSource attributes: "+attrs+"\nOptions:\n"+tail
    assert fmt(rows,attributes)==full["prompt"] and base["options"]==full["options"]
    out=dict(baseline_original=base["prompt"], full_original=full["prompt"],
             empty_full_attributes=fmt("| No retrieved records.",attributes),
             session_only=fmt("\n".join(lines[:2]),attributes),business_only=fmt("\n".join(lines[2:]),attributes),
             full_baseline_attributes=fmt(rows,json.dumps(alt,ensure_ascii=False)))
    labels=[]
    for line in lines[2:]:
        match=re.match(r"\| (CASE-\d\d)\b",line)
        labels.append(match.group(1) if match else "unprefixed")
    if len(set(labels))>1:
        for label in sorted(set(labels)):
            kept=lines[:2]+[line for group,line in zip(labels,lines[2:]) if group!=label]
            out["omit_"+label]=fmt("\n".join(kept),attributes)
    return out


def run(blind_end):
    plan=register()
    grade=ref(AREA/"review/overall-gate.json")
    blind=ref(blind_end.resolve())
    assert checked(blind).is_relative_to(AREA) and checked(blind).name=="end.json" and "blind" in str(checked(blind))
    d=read(checked(grade))
    jobs=[]
    for mode,g in d["regimes"].items():
        cells=load(g["evidence"])
        for t,s in sorted(g["harms"]+g["gains"]):
            base,full=(cells[t,a,s][1] for a in ("baseline","D_full"))
            for condition,prompt in treatments(base,full).items():
                jobs.append((mode,t,s,condition,prompt,base if condition=="baseline_original" else full))
    protocol=immutable(HERE/"selected.json",dict(registration=plan,grade=grade,blind_native_seal=blind,
        keys=[(m,t,s,c) for m,t,s,c,_,_ in jobs]))
    raw=HERE/"receiver.sqlite"
    ep=HERE/"end.json"
    if ep.exists():
        assert read(ep)["protocol"]==protocol and read(ep)["raw"]==ref(raw)
        return ref(ep)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=ZIP
    with TemporaryDirectory(prefix="eaief-capability-attribution-",ignore_cleanup_errors=True) as tmp, closing(sqlite3.connect(raw)) as db:
        home=Path(tmp);candidate_env.stage(home,"trial")
        host=bind_host(home)
        model=host(home/".runtime/verified",trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
        db.execute("CREATE TABLE IF NOT EXISTS observations(mode,task,seed,condition,started,finished,raw BLOB,sha256,PRIMARY KEY(mode,task,seed,condition))")
        done=set(db.execute("SELECT mode,task,seed,condition FROM observations"))
        with model.server() as infer:
            for mode,t,s,c,prompt,anchor in jobs:
                key=mode,t,s,c
                if key in done:continue
                tokens=model.tokenize(prompt)
                assert len(tokens)+2<=1024
                body=dict(anchor["receipt"]["body"],prompt=tokens)
                if c in NAMES[:2]:assert body==anchor["receipt"]["body"]
                sent=wire(body);start=trial.stamp()
                response=infer(sent)
                assert response["tokens_evaluated"]==len(tokens) and not response["truncated"] and response["prompt"]==prompt
                observation=wire(dict(prompt=prompt,body=body,body_sha256=sha256(sent).hexdigest(),response=response))
                with db:
                    db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?,?,?)",(*key,start,trial.stamp(),observation,sha256(observation).hexdigest()))
        assert db.execute("SELECT count(*) FROM observations").fetchone()[0]==len(jobs)
    return immutable(ep,dict(protocol=protocol,finished=trial.stamp(),raw=ref(raw)))


if __name__=="__main__":
    print(register() if sys.argv[1:]==["register"] else run(Path(sys.argv[1])))
