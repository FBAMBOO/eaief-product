"""Reconstruct the fresh two-register verdict and independently check matched native results using integer counts."""
from collections import Counter,defaultdict
import json
from pathlib import Path
from random import Random
import re
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_retrieval_transfer_037 as transfer
from seal_identity_transfer_040 import PANEL,KEY,AAD
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=PANEL.parent
RUN=BASE/"blind-native-036"


def derive(question,source,options):
    a,b=re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.",question).groups()
    yes,first,no,second,missing=re.findall(r"'([^']+)'",question)
    assert a!=b and set(options)=={first,second,missing}
    records=[json.loads(x.removeprefix("Final pair finding ")) for x in source.splitlines() if x.startswith("Final pair finding ")]
    hits=[row["finding"] for row in records if len(row["pair"])==2 and set(row["pair"])=={a,b}]
    assert len(hits)<=1
    return {yes:first,no:second}[hits[0]] if hits else missing


def verify():
    end=read(RUN/"end.json");reg=read(checked(end["registration"]));plan=read(checked(reg["protocol"]))
    assert reg["scorer"]==ref(Path(__file__).resolve())==plan["scorer"] and plan["comparator_review"]==ref(Path(transfer.__file__).resolve())
    for k in ("normal_runner","worker_origin","worker","runner","subject"):checked(plan[k])
    for k in ("source","supply","model_adapter","predecessor","development_native_end"):checked(reg[k])
    assert reg["candidates"]=={"036":plan["candidate"]} and reg["descriptor"]==plan["subject"] and plan["commitment"]==reg["commitment"]
    obj=read(checked(reg["descriptor"]));assert (obj["candidate"],obj["assets"]["weights"],obj["source"],obj["adapter"])==(plan["candidate"],reg["weights"],reg["supply"],reg["model_adapter"])
    assert (obj["input_plus_output_tokens"],obj["output_tokens"],obj["parallel_receivers"])==(1024,2,1)
    assert read(checked(reg["predecessor"]))["finished"]<=reg["registered_at"] and read(checked(reg["development_native_end"]))["finished"]<=reg["registered_at"]
    commit=read(checked(reg["commitment"]));qs={q["id"]:q for q in read(checked(reg["public"]))}
    weight=Path(read(checked(reg["supply"]))["cached"])
    for p in commit["option_lengths"]:
        arr=json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],
                         input=p["label"].encode(),capture_output=True,check=True).stdout)
        assert len(arr)==p["tokens"]==5 and len(p["label"])==len(p["label"].encode())==p["characters"]==p["utf8"]==15
    for q in qs.values():
        assert q["id"] not in q["question"] and q["id"] not in q["record"] and len(q["record"])>640
        choices=q["orders"][0]
        assert q["orders"]==[choices[i:]+choices[:i] for i in range(3)]
    transfer.location=lambda track:(PANEL,KEY,AAD)
    transfer.solve=derive
    score=transfer.audit("identity-transfer",["036"],inspect,Path(__file__).resolve())
    grade=read(checked(score));oracle=read(checked(read(checked(grade["oracle_release"]))["opened"]))
    gold={r["id"]:r for r in oracle["items"]};assert qs.keys()==gold.keys() and len(qs)==24
    families=defaultdict(list)
    for ident,r in gold.items():
        q=qs[ident];choice=q["orders"][0]
        assert derive(q["question"],q["record"][:640],choice)==derive(q["question"],q["record"],choice)==r["target"]
        assert derive(q["question"],"",choice)==r["no_source_supported"]
        families[r["pair"]].append((ident,r["state"]))
    assert len(families)==6 and all({s for _,s in cases}=={"same","different","other_pair","unassessed"} and len(cases)==4 for cases in families.values())
    tally={};decisions={};raw_by_key={(r["mode"],r["id"],r["seed"],r["arm"]):r for r in grade["items"]}
    assert len(raw_by_key)==288
    for mode in ("fixed","free"):
        by_state=defaultdict(Counter);positions=Counter();pairs=Counter();numerators=[]
        by_label=defaultdict(Counter);good_reversals=0
        for fam,entries in sorted(families.items()):
            numerator=0;outcomes={}
            for ident,state in sorted(entries):
                g=gold[ident];positions_seen=[]
                for seed in (42,43,44):
                    opts=qs[ident]["orders"][seed-42];letter="ABC"[opts.index(g["target"])]
                    positions_seen.append(letter);positions[letter]+=1
                    curr=[raw_by_key[mode,ident,seed,arm] for arm in ("D_full","baseline")]
                    full,base=[item["actual"]==g["target"] for item in curr];outcomes[state,seed]=full
                    numerator+=int(full)-int(base)
                    category="both" if full and base else "gained" if full else "lost" if base else "neither"
                    pairs[category]+=1;by_label[letter][category]+=1
                    by_state[state].update(n=1,full=int(full),baseline=int(base),gained=int(full and not base),lost=int(base and not full))
                assert set(positions_seen)==set("ABC")
            good_reversals+=sum(outcomes["same",s] and outcomes["different",s] for s in (42,43,44))
            numerators.append(numerator)
        assert positions==dict.fromkeys("ABC",24)
        rng=Random(9246);draws=sorted(sum(rng.choices(numerators,k=6)) for _ in range(10000))
        low,high=draws[249],draws[9749];comparison=grade["comparisons"][mode]["contrasts"]
        report=comparison["036_retrieval"];assert pairs==report["paired"] and abs(sum(numerators)/72-report["delta"])<1e-12
        assert all(abs(a/72-b)<1e-12 for a,b in zip((low,high),report["ci95"],strict=True)) and (100*low>=-5*72)==report["noninferior"]
        assert comparison["036_decisive_reversal"]==dict(paired_orders=18,both_states_correct=good_reversals)
        tally[mode]=dict(by_state=by_state,by_target_letter=by_label,paired_counts=pairs,correct_positions=positions,
                         paired_opposites_both_correct=good_reversals,paired_opposites=18,family_numerators=numerators,
                         lower_count=low,upper_count=high,denominator=72,noninferior=report["noninferior"])
        decisions[mode]=report["noninferior"]
    return immutable(BASE/"review/identity-case-review.json",dict(program=ref(Path(__file__).resolve()),standard_score=score,
        receipt=ref(RUN/"end.json"),protocol=reg["protocol"],regimes=tally,all_noninferior=all(decisions.values()),
        physical_decisions=grade["costs"]["036"]["sent"],raw_count=288,source_access_and_withdrawals=grade["fidelity"]["036"],
        evaluation_scope="Diagnostic transfer only; established versus distinct identities, other pairs and unestablished comparison separated. Native 036/7B profile. Existing qualification rules remain separately bound."))


if __name__=="__main__":print(verify())
