"""Compare original and post-release blind paired strata, including a true three-option rotation audit."""
from collections import Counter,defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from verify_choice_position_037 import AREA,MODES,blind,count_states,originals,stratified
from verify_system_original_quality_025 import load
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()


def rotation_audit(rows):
    groups=defaultdict(list)
    for r in rows:
        groups[r["task"]].append(r)
    details=[]
    patterns=Counter()
    for t,parts in sorted(groups.items()):
        parts.sort(key=lambda p:p["seed"])
        assert [p["seed"] for p in parts]==[42,43,44]
        orders=[p["order_in_first_seed"] for p in parts]
        # Identity is the text's index in the first seed, never the model answer or the gold label.
        positions=[[order.index(i) for order in orders] for i in range(3)]
        all_rotate=all(len(set(slots))==3 for slots in positions)
        gold_rotates=len({p["gold_slot"] for p in parts})==3
        assert not all_rotate or gold_rotates
        patterns["all_options_in_all_positions"]+=int(all_rotate)
        patterns["only_target_covers_all_positions"]+=int(gold_rotates and not all_rotate)
        patterns["target_does_not_cover_all_positions"]+=int(not gold_rotates)
        details.append(dict(task=t,placements_for_each_option=[[ "ABC"[v] for v in slots] for slots in positions],
                            all_options_rotate=all_rotate,correct_option_rotates=gold_rotates))
    assert len(details)==24 and sum(patterns.values())==24
    return dict(question_counts=patterns,questions=details)


def side_by_side(left,right,dimension):
    a,b=left[dimension],right[dimension]
    return {k:dict(original_035_7B=a.get(k),fresh_blind_035_7B=b.get(k)) for k in sorted(set(a)|set(b))}


def displayed_orders(row,totals):
    pattern=r"^A\. (.+)\nB\. (.+)\nC\. (.+?)<\|im_end\|>"
    def extract(text):
        [options]=re.findall(pattern,text,re.MULTILINE)
        return [json.loads(option) for option in options]
    assert extract(row["prompt"])==row["options"]
    totals["prepared"]+=1
    if row["delivery"]:
        native=row["delivery"]["response"]
        assert extract(native["prompt"])==row["options"]
        totals["sent_native_echo_verified"]+=1
        totals["native_truncated"]+=int(native["truncated"])
    else:
        assert row["receipt"] is None
        totals["not_sent"]+=1


def compare():
    original_pin=originals()
    old=read(checked(original_pin))
    fresh=blind()
    principal=old["profiles"]["035_7B"]
    assert (fresh["candidate"],fresh["weights"])==(principal["candidate"],principal["weights"])
    rendering={}
    for name,pin in old["signed_scores"].items():
        grade=read(checked(pin))
        counters=Counter()
        for mode in MODES:
            for _,row,_,_ in load(grade["regimes"][mode]["evidence"]).values():
                displayed_orders(row,counters)
        assert counters["prepared"]==288
        rendering[name]=counters
    counters=Counter()
    sealed=read(checked(fresh["native_seal"]))
    for pin in read(checked(sealed["versions"]["035"]))["raw"]:
        with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for raw,digest in db.execute("SELECT raw,sha256 FROM cells"):
                assert sha256(raw).hexdigest()==digest
                displayed_orders(json.loads(raw),counters)
    assert counters["prepared"]==288
    rendering["fresh_blind_035_7B"]=counters
    comparisons={}
    for m in MODES:
        a=principal["budgets"][m]
        b=fresh["budgets"][m]
        ao,bo=rotation_audit(a["pairs"]),rotation_audit(b["pairs"])
        assert bo["question_counts"]["all_options_in_all_positions"]==24
        # The no-retrieval and full arms share exactly the same displayed options within each paired key.
        original_rotation={r["task"] for r in ao["questions"] if r["correct_option_rotates"]}
        original_full_rotation={r["task"] for r in ao["questions"] if r["all_options_rotate"]}
        joint=["gold_slot","order_pattern","length_rank","length_tied"]
        comparisons[m]=dict(
            overall=dict(original=a["paired"],blind=b["paired"]),
            placement=side_by_side(a,b,"by_gold_position"),
            option_length_rank_and_tie=side_by_side(a,b,"by_correct_length_rank"),
            placement_and_length_rank=side_by_side(a,b,"by_gold_position_and_length"),
            number_of_correct_positions=side_by_side(a,b,"by_gold_position_coverage"),
            complete_order_diversity=side_by_side(a,b,"by_order_pattern"),
            joint_gold_position_order_and_length=dict(original=stratified(a["pairs"],joint),blind=stratified(b["pairs"],joint)),
            questions_with_identical_valid_answer_text_at_all_three_seeds={
                name:{arm:sum(r[arm+"_same_semantic_answer"] for r in group["task_rows"]) for arm in ("baseline","full")}
                for name,group in (("original",a),("blind",b))},
            actual_all_option_rotation=dict(original=ao,blind=bo),
            correct_option_all_three_positions_only=dict(original=count_states([p for p in a["pairs"] if p["task"] in original_rotation]),
                                                      blind=b["paired"]),
            all_three_options_in_all_three_positions=dict(original=count_states([p for p in a["pairs"] if p["task"] in original_full_rotation]),blind=b["paired"]))
    return immutable(AREA/"paired-panel-comparison.json",dict(program=ref(SELF),originals=original_pin,blind=fresh,
        candidate=fresh["candidate"],weights=fresh["weights"],actual_rendered_option_order_checks=rendering,
        paired_panel_comparisons=comparisons,
        scope="Observed matched changes, with both directions and denominators. Original and blind cases are distinct panels: even conditional on displayed position and answer-length rank, these are descriptive associations, not a randomized estimate of positional bias. A repeated question/seed across budgets is not another independent question.",
        units="Within each budget, each profile has 24 questions times 3 seeds. An absent stratum is null. Correct choices are ranked by Unicode character length from longest; ties are separate. Rejected or truncated calls stay in their original paired scoring denominator."))


if __name__=="__main__":
    print(compare())
