"""Reconcile all original gate pairs and grade the crossed record interventions from native receipts."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_retrieval_diagnosis_031 import AREA, OLD, ROOT, LAYOUTS
from verify_system_original_quality_025 import load
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable


def verify():
    end=ref(AREA/"end.json")
    run=read(checked(end))
    plan=read(checked(run["registration"]))
    assert plan["original"]==ref(OLD)
    checked(plan["program"])
    base=read(OLD)
    summary={}
    cases=[]
    paired=[]
    with closing(sqlite3.connect(checked(run["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        for mode,panel in sorted(base["regimes"].items()):
            native=load(panel["evidence"])
            scores={(k["task"],k["seed"],k["arm"]):k for k in panel["keys"]}
            counts=Counter()
            for t,s in sorted({(t,s) for t,s,_ in scores}):
                records=[native[t,a,s] for a in ("baseline","D_full")]
                old,full=[r[1] for r in records]
                points=[scores[t,s,a] for a in ("baseline","D_full")]
                expected=points[0]["expected"]
                assert old["options"]==full["options"] and expected==points[1]["expected"]
                orig=[v[1]["delivery"]["response"]["content"].strip() for v in records]
                assert all(p["raw"]==v[0] and p["actual"]==c and p["correct"]==(c==expected) for p,v,c in zip(points,records,orig))
                before,after=[c==expected for c in orig]
                state=("both_correct" if after else "harm") if before else ("gain" if after else "both_wrong")
                counts[state]+=1
                entry=dict(mode=mode,task=t,seed=s,baseline=orig[0],full=orig[1],gold=expected,result=state,
                           raw=[r[0] for r in records],options=full["options"])
                paired.append(entry)
                if before==after:
                    continue
                inputs={};letters={};evidence={}
                for cond,start,stop,raw,h in db.execute("select condition,started,finished,raw,sha256 from cells where mode=? and task=? and seed=?",(mode,t,s)):
                    assert sha256(raw).hexdigest()==h and plan["registered_at"]<=start<=stop<=run["finished"]
                    d=json.loads(raw);body=d["body"];out=d["response"];letters[cond]=out["content"].strip();evidence[cond]=h
                    assert sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()==d["submitted_sha256"]
                    assert body|{"prompt":None}==old["receipt"]["body"]|{"prompt":None}
                    assert out["tokens_evaluated"]==len(body["prompt"]) and out["tokens_predicted"] in (1,2) and not out["truncated"]
                    assert Path(out["model"])==Path(old["delivery"]["response"]["model"])
                    h1,r1=d["prompt"].split("Authorized records:\n");rd,h2=r1.split("\nQuestion:\n");inputs[cond]=json.loads(rd)
                    assert full["prompt"].startswith(h1+"Authorized records:\n") and full["prompt"].endswith("\nQuestion:\n"+h2)
                    if cond in LAYOUTS[:2]:
                        observed=old if cond==LAYOUTS[0] else full
                        assert d["prompt"]==observed["prompt"] and body==observed["receipt"]["body"]
                assert set(inputs)==set(LAYOUTS)
                bd,fd=inputs[LAYOUTS[0]],inputs[LAYOUTS[1]]
                assert bd["text"]==old["evidence"][0]["text"] and fd["text"]==full["evidence"][0]["text"]
                lines=fd["text"].splitlines()
                for label,exp in (("text_only_change",dict(bd,text=fd["text"])),("label_only_change",dict(fd,text=bd["text"])),
                                  ("context_lines",dict(fd,text="\n".join(lines[:2]))),("business_lines",dict(fd,text="\n".join(lines[2:])))):
                    assert inputs[label]==exp
                assert [letters[k] for k in LAYOUTS[:2]]==orig
                cases.append(dict(**entry,source=fd["text"],operations=full["operations"],source_pins=full["source_pins"],
                    question=json.loads(full["prompt"].split("\nQuestion:\n")[1].split("\nOptions:\n")[0]),
                    letters=letters,observations=evidence,tokens=[p["input_tokens"] for p in points]))
            assert sum(counts.values())==panel["per_arm"]==72
            summary[mode]=dict(counts)
        assert len(cases)*len(LAYOUTS)==db.execute("select count(*) from cells").fetchone()[0]
    assert set(map(tuple,plan["keys"]))=={(r["mode"],r["task"],r["seed"]) for r in cases}
    return immutable(AREA/"independent.json",dict(program=ref(Path(__file__).resolve()),original=ref(OLD),registration=run["registration"],
        execution=end,raw=run["raw"],candidate=base["candidate"],model=plan["model"],totals=summary,
        paired=paired,discordant=cases,intervention_calls=len(cases)*len(LAYOUTS),
        scope="Controlled local model replay on every original discordance. Text and reference labels were varied independently. Partial records in these diagnostic treatments are not qualification data."))


if __name__=="__main__":
    print(verify())
