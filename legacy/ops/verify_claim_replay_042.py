"""Recalculate raw versus delivered outcomes and resolve every accepted source line independently."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_claim_replay_042 import TRIAL, historical
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable
from verify_line_trial_disposition_041 import compare


def verify(attempt):
    folder=TRIAL/attempt
    seal=ref(folder/"end.json")
    end=read(checked(seal))
    assert end["codes"]=={"036":0,"041":0}
    plan=read(checked(end["registration"]))
    assert plan["verifier"]==ref(Path(__file__).resolve())
    for f in [*end["raw"],plan["program"],plan["subject"],plan["candidate"],plan["questions"],plan["sources"],plan["old_review"]]:
        checked(f)
    prior=read(checked(plan["known_score"]))
    gold={(r["id"],r["mode"],r["arm"],r["seed"]):r for r in prior["keys"]}
    questions={q["id"]:q for q in read(checked(plan["questions"]))}
    source=historical(plan["historical_036"])
    totals={}
    for v in ("036","041"):
        if v=="041":
            source.update(historical([plan["changed_041"]]))
        seen=set()
        table=defaultdict(Counter)
        margins=defaultdict(list)
        path=folder/("return-"+v+".jsonl")
        for line in path.read_bytes().splitlines():
            row=json.loads(line)
            k=tuple(row[n] for n in ("id","mode","arm","seed"))
            assert k not in seen
            seen.add(k)
            ident,mode,arm,seed=k
            old,h=source[k]
            r=gold[k]
            q=questions[ident]
            options=q["orders"][seed-42]
            symbol=old["delivery"]["response"]["content"]
            assert row["raw_row"]==h and row["raw_choice"]==symbol and row["withdrawn_calls"]==0
            delivered=row["returned"]
            verdict=delivered["claim_verification"]
            picked=options["ABC".index(symbol)] if symbol in ("A","B","C") else None
            expected=r["target"]
            missing=re.findall(r"'([^']+)'",q["question"])[-1]
            has_final=arm=="D_full" and expected!=missing
            out=delivered["response"]["content"]
            actual=options["ABC".index(out)] if out is not None else None
            assert actual==verdict["option"] and delivered["status"]==delivered["response"]["status"]==verdict["status"]
            assert set(delivered["response"])=={"content","status"} and delivered["body_sha256"]==old["delivery"]["body_sha256"]
            assert delivered["native_response_sha256"]==sha256(json.dumps(old["delivery"]["response"]).encode()).hexdigest()
            verified=verdict["status"]=="verified"
            assert verified==(has_final and picked==expected)
            assert actual==(expected if verified else None if has_final else missing)
            if verified:
                [w]=verdict["witnesses"]
                [d]=old["documents"]
                text=d["text"].splitlines()[w["line"]-1]
                assert w["root"]==d["root"] and w["source"]==d["source_ref"] and w["evidence"]==d["evidence_ref"]
                assert w["line_sha256"]==sha256(text.encode()).hexdigest()
                assert text.startswith("Final pair finding {")
                record=json.loads(text[text.index("{"):])
                words=re.findall(r"'([^']+)'",q["question"])
                assert set(record["pair"])==set(re.search(r"compare (\S+) with (\S+)\.",q["question"]).groups())
                assert dict(zip(words[:4:2],words[1:4:2]))[record["finding"]]==expected
            t=table[mode,arm,r["state"]]
            t.update(n=1,raw_correct=int(picked==expected),delivered_correct=int(actual==expected),verified=int(verified),
                     valid_positive=int(has_final),valid_correct_raw_withheld=int(has_final and picked==expected and not verified),
                     valid_positive_withheld=int(has_final and not verified),unsupported_substantive_delivered=int(not has_final and verified))
            margins[mode,"raw"].append((r["family"],ident,seed,arm,picked==expected))
            margins[mode,"delivered"].append((r["family"],ident,seed,arm,actual==expected))
        assert len(seen)==288 and seen==set(gold)
        totals[v]=dict(cells=[dict(mode=m,arm=a,state=s,**count) for (m,a,s),count in sorted(table.items())],
            paired={m:{phase:compare(margins[m,phase],6) for phase in ("raw","delivered")} for m in ("fixed","free")})
    return immutable(folder/"independent-review.json",dict(program=ref(Path(__file__).resolve()),end=seal,
        gold=plan["known_score"],statistics=totals,calls_to_original_model=0,verified_native_request_replays=576,
        blocked_post_withdrawal_submissions=576,scope="Opened historical identity panel. Old native decisions are preserved. The new distribution really solicited the matching registered response over loopback and gated its caller-visible result on live sources. Qualification of new questions is separate."))


if __name__=="__main__":
    print(verify(sys.argv[1]))
