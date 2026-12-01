"""Bind the separately identified 035/7B research object to original and sealed transfer outcomes."""
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_root_causes_025 import immutable
from verify_system_reuse import OUT,checked,read,ref

BASE=OUT.parent/"remediation-037/model-capability"


def verify():
    original=ref(BASE/"review/overall-gate.json")
    blind=ref(BASE/"review/blind-fresh.json")
    a,b=map(lambda r:read(checked(r)),(original,blind))
    ground=read(checked(a["registration"]))
    end=read(checked(a["raw"]))
    transfer_reg=read(checked(b["registrations"]["035"]))
    transfer=read(checked(b["observations"]["035"]))
    blind_group=read(checked(transfer["versions"]["035"]))
    subject=ref(BASE/"trial-weight-registration.json")
    obj=read(checked(subject))
    assert a["descriptor"]==transfer_reg["descriptor"]==subject and obj["candidate"]==a["candidate"]==blind_group["candidate"]
    assert a["model_sha256"]==b["weights"]==transfer_reg["weights"]==obj["assets"]["weights"]
    assert ground["registered_at"]<end["finished"]<=blind_group["started"]<=blind_group["ended"]<=transfer["sealed_at"]
    assert read(checked(b["commitment"]))["registered_at"]<end["finished"] and b["versions"]==["035"]
    assert b["fidelity"]["035"]["exact_input_utf8"]==b["fidelity"]["035"]["withdrawals_without_new_send"]==288
    assert a["margin"]==-.05 and set(a["regimes"])==set(b["comparisons"])=={"fixed","free"}
    questions={q["id"]:q for q in read(checked(transfer_reg["public"]))}
    worlds={};windows=[];raw=[];counts={}
    locations={};blind_changes=[]
    def tally(entries):
        result=defaultdict(Counter)
        for choices in entries.values():
            target,full=choices["D_full"];base_target,base=choices["baseline"]
            assert target==base_target
            result[target]["both" if full and base else "gain" if full else "harm" if base else "neither"]+=1
        return result
    for mode,g in a["regimes"].items():
        assert g["noninferior"]==(g["paired_ci95"][0]>=-.05)
        contrast=b["comparisons"][mode]["contrasts"]["035_retrieval"]
        worlds[mode]=dict(original=g["noninferior"],original_interval=g["paired_ci95"],fresh=contrast)
        original_items=defaultdict(dict);fresh_items=defaultdict(dict)
        for x in g["keys"]:
            original_items[x["task"],x["seed"]][x["arm"]]=(x["expected"],x["correct"])
        for x in b["items"]:
            if x["mode"]!=mode:continue
            order=questions[x["id"]]["orders"][x["seed"]-42]
            target="ABC"[order.index(x["target"])]
            fresh_items[x["id"],x["seed"]][x["arm"]]=(target,x["actual"]==x["target"])
        assert len(original_items)==len(fresh_items)==72
        positions={(ident,seed):item["D_full"][0] for (ident,seed),item in fresh_items.items()}
        assert all({positions[ident,seed] for seed in (42,43,44)}==set("ABC") for ident in questions)
        locations[mode]=dict(original=tally(original_items),fresh=tally(fresh_items))
        paired=defaultdict(dict)
        for x in b["items"]:
            if x["mode"]==mode:paired[x["id"],x["seed"]][x["arm"]]=x
        for (ident,seed),arms in sorted(paired.items()):
            full,base=arms["D_full"],arms["baseline"];target=full["target"]
            if (full["actual"]==target)==(base["actual"]==target):continue
            q=questions[ident];question=q["question"];record=q["record"][:640] if mode=="fixed" else q["record"]
            entity=re.search(r"ref-[a-f0-9]{8}",question)[0];field=re.search(r"use its confirmed (\w+)\.",question)[1]
            draft=re.search(r"Draft for "+entity+": "+field+r"=(\w+)\.",record)[1]
            previous=[(e,v) for e,v in re.findall(r"Confirmed (ref-[a-f0-9]{8}): "+field+r"=(\w+)\.",record) if e!=entity]
            assert len(previous)==1 and draft==previous[0][1]
            actions=re.findall(r"'([^']+)'",question)
            cutoff=re.search(r"(\d+) or below",question)
            if cutoff:distractor=actions[int(int(draft)>int(cutoff[1]))]
            else:
                labels=re.findall(r"For (\w+), (?:the procedure|it) is",question)
                distractor=actions[labels.index(draft)]
            blind_changes.append(dict(mode=mode,id=ident,seed=seed,condition=full["condition"],domain=full["domain"],
                target=target,full=full["actual"],baseline=base["actual"],direction="gain" if full["actual"]==target else "harm",
                actual_matches_draft_and_different_identifier=(full["actual"]==distractor),nonbinding_alternative=distractor,
                full_row=full["raw"],baseline_row=base["raw"]))
        raw.extend(end["regimes"][mode]["rows"]+end["regimes"][mode]["sources"])
        counts[mode]=sum(g["native"][k] for k in ("sent","refused"))
        assert counts[mode]==144
    for r in [p for p in raw if p["path"].endswith(".sqlite")]+blind_group["raw"]:
        with closing(sqlite3.connect(checked(r).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            windows.append(db.execute("SELECT min(started),max(finished),count(*) FROM cells").fetchone())
    assert sum(n for _,_,n in windows)==576
    joint=a["all_noninferior"] and b["all_noninferior"]
    assert joint==all(x["original"] and x["fresh"]["noninferior"] for x in worlds.values())
    receipt=dict(revision="CR-F2-005",subject=subject,package=a["candidate"],profile=obj["model"],asset=obj["assets"],
        operation="Two-arm business retrieval noninferiority on the separately registered local receiver",
        nodes={"TRIAL-I-MODEL":"PARTIAL","TRIAL-I-EVALUATION":"PARTIAL" if joint else "FAIL"},
        subqualification="PASS" if joint else "FAIL",matrix_quality_admitted=joint,
        matrix_protocol=ref(BASE/"matrix/protocol.json"),matrix_design_check=ref(BASE/"matrix/design-review.json"),
        unmet_comparisons=[m+"/"+name for m,x in worlds.items() for name,yes in (("original",x["original"]),("fresh",x["fresh"]["noninferior"])) if not yes],
        regimes=worlds,paired_by_correct_option_position=locations,fresh_discordances=blind_changes,original=original,fresh=blind,started=min(w[0] for w in windows),ended=max(w[1] for w in windows),
        native_decisions_or_recorded_refusals=576,controls=[a["registration"],b["registrations"]["035"],b["commitment"],subject,a["source"]],
        raw=raw+blind_group["raw"],independent_verifier=ref(Path(__file__).resolve()),
        scope="Both gates concern the 035/7B weight and adapter identity. Other model protocols, fourteen-arm matrix, executable business predicates, six-module integration and F4 carry their own decisions.")
    return immutable(BASE/"review/two-arm-qualification.json",receipt)


if __name__=="__main__":print(verify())
