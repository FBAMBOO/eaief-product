"""Describe matched retrieval changes by answer position, order coverage and answer length."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import sqlite3

from verify_system_original_quality_025 import load,score
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
BASE=OUT.parent
AREA=BASE/"remediation-037/node-work/choice-position"
CAP=BASE/"remediation-037/model-capability"
MODES=("fixed","free")
SEEDS=(42,43,44)
ARMS=("baseline","D_full")
PROFILES={"035_0.5B":BASE/"remediation-035/review/overall-gate.json",
          "037_0.5B":BASE/"remediation-037/review/overall-gate.json","035_7B":CAP/"review/overall-gate.json"}


def count_states(rows):
    tally=Counter(row["state"] for row in rows)
    both,gain,harm,neither=[tally[k] for k in ("both","gain","harm","neither")]
    assert len(rows)==both+gain+harm+neither
    return dict(n=len(rows),both=both,gain=gain,harm=harm,neither=neither,
                baseline_correct=both+harm,full_correct=both+gain,net=gain-harm,
                harm_rate_among_baseline_correct=harm/(both+harm) if both+harm else None,
                gain_rate_among_baseline_wrong=gain/(gain+neither) if gain+neither else None)


def stratified(rows,fields):
    groups=defaultdict(list)
    for r in rows:
        groups["/".join(str(r[k]) for k in fields)].append(r)
    return {k:count_states(items) for k,items in sorted(groups.items())}


def analyze(cells,grade_counts):
    tasks=sorted({task for task,_,_ in cells})
    assert len(tasks)==24 and set(cells)=={(t,a,s) for t in tasks for a in ARMS for s in SEEDS}
    details=[]
    by_task=[]
    seed_pairs=defaultdict(Counter)
    for t in tasks:
        raw=[cells[t,"baseline",s] for s in SEEDS]
        gold=raw[0]["target"]
        orders=[r["options"] for r in raw]
        assert all(set(order)==set(orders[0]) and len(set(order))==3 for order in orders)
        permutation_count=len(set(map(tuple,orders)))
        gold_slots=["ABC"[order.index(gold)] for order in orders]
        coverage=len(set(gold_slots))
        lengths={opt:len(opt) for opt in orders[0]}
        rank=1+sum(length>len(gold) for length in lengths.values())
        tied=sum(length==len(gold) for length in lengths.values())>1
        order_tag={1:"all_same",2:"one_repeated",3:"all_distinct"}[permutation_count]
        per_task=[]
        for i,s in enumerate(SEEDS):
            baseline,full=[cells[t,a,s] for a in ARMS]
            assert baseline["target"]==full["target"]==gold and baseline["options"]==full["options"]==orders[i]
            c,f=baseline["correct"],full["correct"]
            state=("both" if f else "harm") if c else ("gain" if f else "neither")
            per_task.append(dict(task=t,seed=s,gold_slot=gold_slots[i],length_rank=rank,length_tied=tied,
                gold_chars=len(gold),option_char_lengths=[lengths[o] for o in orders[i]],order_pattern=order_tag,covered_gold_positions=coverage,
                order_in_first_seed=[orders[0].index(value) for value in orders[i]],state=state,
                baseline_slot=baseline["slot"],full_slot=full["slot"],baseline_raw=baseline["hash"],full_raw=full["hash"]))
        for i,j in combinations(range(3),2):
            tag="same_permutation" if orders[i]==orders[j] else "different_permutation"
            c=seed_pairs[tag]
            c["pairs"]+=1
            c["gold_moved"]+=int(gold_slots[i]!=gold_slots[j])
            for arm in ARMS:
                x,y=[cells[t,arm,s] for s in (SEEDS[i],SEEDS[j])]
                c[arm+"_both_valid"]+=int(x["selected"] is not None and y["selected"] is not None)
                c[arm+"_same_valid_option"]+=int(x["selected"] is not None and x["selected"]==y["selected"])
                c[arm+"_same_valid_letter"]+=int(x["slot"] is not None and x["slot"]==y["slot"])
        details.extend(per_task)
        choices={a:[cells[t,a,s]["selected"] for s in SEEDS] for a in ARMS}
        consistency={a:(None not in options and len(set(options))==1) for a,options in choices.items()}
        by_task.append(dict(task=t,correct_position_sequence=gold_slots,distinct_orders=permutation_count,covered_gold_positions=coverage,
            length_rank=rank,length_tied=tied,baseline_same_semantic_answer=consistency["baseline"],full_same_semantic_answer=consistency["D_full"],
            paired=count_states(per_task)))
    totals=count_states(details)
    assert {k:totals[k] for k in ("both","neither")}=={k:grade_counts.get(k,0) for k in ("both","neither")}
    assert totals["gain"]==grade_counts.get("gained",0) and totals["harm"]==grade_counts.get("lost",0)
    return dict(paired=totals,by_gold_position=stratified(details,["gold_slot"]),
        by_order_pattern=stratified(details,["order_pattern"]),by_gold_position_coverage=stratified(details,["covered_gold_positions"]),
        by_correct_length_rank=stratified(details,["length_rank","length_tied"]),
        by_gold_position_and_length=stratified(details,["gold_slot","length_rank","length_tied"]),
        changed_direction_by_position=stratified([r for r in details if r["state"] in ("gain","harm")],["baseline_slot","full_slot","gold_slot"]),
        task_design={f"{orders}_orders/{places}_correct_positions":n for (orders,places),n in sorted(Counter(
            (q["distinct_orders"],q["covered_gold_positions"]) for q in by_task).items())},
        pairwise_seed_comparison=dict(seed_pairs),task_rows=by_task,pairs=details)


def originals():
    grades={}
    result={}
    design={}
    for name,path in PROFILES.items():
        pin=ref(path)
        gate=read(checked(pin))
        plan=read(checked(gate["registration"]))
        grades[name]=pin
        prof={}
        for m in MODES:
            parent=read(checked(plan["sources"][m]["parent"]))
            frozen=read(checked(parent["preexisting_key"]))
            standard={q["id"]:q["expected"] for q in read(checked(parent["standard"]))["tasks"]}
            group=gate["regimes"][m]
            reviewed={(v["task"],v["arm"],v["seed"]):v for v in group["keys"]}
            cells={}
            for key,(digest,row,_,_) in load(group["evidence"]).items():
                t,a,s=key
                record=reviewed[key]
                target=standard[t]
                options=row["options"]
                assert frozen[t][str(s)]==record["expected"]=="ABC"[options.index(target)] and digest==record["raw"]
                letter,correct,_,_=score(row,key,record["expected"])
                assert (letter,correct)==(record["actual"],record["correct"])
                cells[key]=dict(hash=digest,options=options,target=target,slot=letter,
                    selected=options["ABC".index(letter)] if letter is not None and not row["delivery"]["response"]["truncated"] else None,correct=correct)
                assert design.setdefault((t,s),(tuple(options),target))==(tuple(options),target)
            prof[m]=analyze(cells,group["paired"])
        result[name]=dict(candidate=gate["candidate"],weights=gate["model_sha256"],budgets=prof)
    return immutable(AREA/"originals.json",dict(program=ref(SELF),signed_scores=grades,profiles=result,
        modes=list(MODES),seeds=list(SEEDS),reference_arms=list(ARMS),unique_original_task_seed_pairs=len(design),
        convention="Rank 1 is greatest Unicode character length. Ties are explicit. A gain is baseline wrong and full correct, a harm is baseline correct and full wrong. Rate denominators use the corresponding baseline subset.",
        interpretation="Within a key the arms share the options in identical positions. Across seeds, option permutation and seed vary together. The 24 tasks repeat across budgets and profiles. Counts are conditional associations, not independent trials or a causal attribution to option order or length."))


def blind():
    # Read answers only after the existing independent scorer has emitted its complete signed-input result.
    grade_pin=ref(CAP/"review/blind-fresh.json")
    grade=read(checked(grade_pin))
    exp=read(checked(grade["oracle_release"]))
    seal=grade["observations"]["035"]
    end=read(checked(seal))
    native=read(checked(end["versions"]["035"]))
    panel=read(checked(exp["after"]))
    assert panel["runs"]["035"]==seal and native["ended"]<=end["sealed_at"]<=exp["opened_at"]
    assert grade["track"]=="model-capability" and grade["versions"]==["035"] and end["registration"]==grade["registrations"]["035"]
    assert exp["commitment"]==grade["commitment"]
    commit=read(checked(exp["commitment"]))
    assert exp["opened"]["sha256"]==commit["plaintext_sha256"]
    answers={item["id"]:item["target"] for item in read(checked(exp["opened"]))["items"]}
    registration=read(checked(end["registration"]))
    assert registration["n"]==len(grade["items"])==288 and registration["weights"]==grade["weights"]
    graded={(r["mode"],r["id"],r["arm"],r["seed"]):r for r in grade["items"]}
    cells={m:{} for m in MODES}
    for pin in native["raw"]:
        with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            for t,m,a,s,start,stop,b,h in db.execute("SELECT * FROM cells"):
                assert sha256(b).hexdigest()==h and native["started"]<=start<=stop<=native["ended"]
                row=json.loads(b)
                key=t,a,s
                reviewed=graded[m,t,a,s]
                assert (row["id"],row["mode"],row["arm"],row["seed"])==(t,m,a,s)
                assert key not in cells[m] and reviewed["raw"]==h and answers[t]==reviewed["target"]
                selected=slot=None
                if row["delivery"]:
                    answer=row["delivery"]["response"]
                    assert answer["prompt"]==row["prompt"] and row["receipt"]["body"]["seed"]==s
                    slot=answer["content"].strip()
                    assert slot in ("A","B","C")
                    if not answer["truncated"]:
                        selected=row["options"]["ABC".index(slot)]
                assert selected==reviewed["actual"]
                cells[m][key]=dict(hash=h,options=row["options"],target=answers[t],slot=slot,selected=selected,correct=selected==answers[t])
    profile={m:analyze(cells[m],grade["comparisons"][m]["contrasts"]["035_retrieval"]["paired"]) for m in MODES}
    assert all(list(p["task_design"])==["3_orders/3_correct_positions"] for p in profile.values())
    return dict(native_seal=seal,grade=grade_pin,answer_release=grade["oracle_release"],candidate=native["candidate"],
                weights=grade["weights"],budgets=profile)


def verify():
    prior=originals()
    original=read(checked(prior))["profiles"]["035_7B"]
    fresh=blind()
    assert fresh["candidate"]==original["candidate"] and fresh["weights"]==original["weights"]
    return immutable(AREA/"independent-review.json",dict(program=ref(SELF),original_analysis=prior,blind=fresh,
        study="Retrospective paired stratification of the three original runs and the previously sealed independent 7B blind run. No new model inference or changed scoring.",
        interpretation="The blind panel rotates each option text through all three letters in each question. The original and blind panels contain different tasks, wording and answer-length distributions. Differences between panel totals do not identify the causal effect of placement, length, model, or retrieval."))


if __name__=="__main__":
    import sys
    print(originals() if sys.argv[1:]==["original"] else verify())
