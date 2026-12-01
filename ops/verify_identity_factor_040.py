"""Independently verify all crossed source records, native requests and paired response changes."""
from collections import Counter
from contextlib import closing
from functools import lru_cache
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_system_retrieval_blind_031 as audit
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_native_render_bytes import vocabulary, decode
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

BASE=Path(__file__).resolve().parents[1]/"evidence/system-revision/005/remediation-040/identity-factor"
ORDER=("neither","prototype_only","foreign_final_only","both")


def verify():
    end=read(BASE/"end.json"); plan=read(checked(end["protocol"])); assert plan["reviewer"]==ref(Path(__file__).resolve())
    for k in ("program","ancestor","original_review","worker","candidate","descriptor"): checked(plan[k])
    assert checked(end["predecessor"]).as_posix().endswith(plan["predecessor_path"])
    prior=read(checked(plan["prior"])); reg=read(checked(plan["registration"])); assert prior["registration"]==plan["registration"]
    old={q["id"]:q for q in read(checked(reg["public"]))}; supply=read(checked(reg["supply"]));weight=Path(supply["cached"])
    with weight.open('rb') as f: assert file_digest(f,"sha256").hexdigest()==reg["weights"]==plan["weights"]
    @lru_cache(maxsize=512)
    def ids(prompt):
        return json.loads(subprocess.run([TOKENIZER,"-m",weight,"--stdin","--ids","--no-bos","--no-escape"],
                         input=prompt.encode(),capture_output=True,check=True).stdout)
    vocab=vocabulary(weight); scores={};costs={};panels={};native_hashes={}
    for state in ORDER[:-1]:
        branch=read(checked(end["studies"][state])); registration=read(checked(branch["registration"]))
        assert registration["protocol"]==end["protocol"] and registration["public"]==plan["public"][state]
        assert registration["weights"]==reg["weights"] and registration["candidates"]==reg["candidates"]
        qmap={q["id"]:q for q in read(checked(registration["public"]))};panels[state]=set(qmap)
        assert len(qmap)==6
        with closing(sqlite3.connect(checked(registration["source"]).as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            assert dict(db.execute("SELECT id,body FROM records"))=={k:q["record"] for k,q in qmap.items()}
        for key,variant in qmap.items():
            source=old[key]; assert {k:v for k,v in variant.items() if k!="record"}=={k:v for k,v in source.items() if k!="record"}
            seen=set();left,right=re.search(r"compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.",source["question"]).groups()
            for original,current in zip(source["record"].splitlines(), variant["record"].splitlines(),strict=True):
                assert len(original)==len(current)
                if original.startswith(("Final pair finding {", "Working suggestion {")):
                    role,b=original.split(" {",1);new_role,c=current.split(" {",1); assert role==new_role
                    a,z=json.loads("{"+b),json.loads("{"+c);assert a["pair"]==z["pair"] and set(a)==set(z)=={"pair","finding"}
                    local=role=="Working suggestion"; assert local==(set(a["pair"])=={left,right})
                    enabled=(state=="prototype_only" and local) or (state=="foreign_final_only" and not local)
                    assert (current==original) if enabled else (z["finding"]=="unspecified")
                    assert current in variant["record"][:640];seen.add(role)
                else: assert current==original
            assert seen=={"Final pair finding","Working suggestion"}
        previous=audit.native_tokens,audit.inspect_prompt,audit.MODEL
        audit.native_tokens,audit.inspect_prompt,audit.MODEL=ids,inspect,weight
        try: points,cost=audit.audit_raw(BASE/state,"036",registration,branch,qmap,36)
        finally: audit.native_tokens,audit.inspect_prompt,audit.MODEL=previous
        assert cost["sent"]==36 and not cost["refused"]
        costs[state]=cost; native_hashes[state]=set()
        for key,value in points.items():
            ident,mode,arm,seed=key; assert arm=="D_full" and value["after_withdrawal"]==0
            scores.setdefault((ident,mode,seed),{})[state]=value
        for file in read(checked(branch["versions"]["036"]))["raw"]:
            with closing(sqlite3.connect(checked(file).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for raw,h in db.execute("SELECT raw,sha256 FROM cells"):
                    r=json.loads(raw);d=r["delivery"]["response"]
                    assert decode(ids(r["prompt"]),vocab)==r["prompt"].encode() and r["prompt"]==d["prompt"]
                    assert d["stop_type"]=="eos" and not d["truncated"] and sha256(raw).hexdigest()==h
                    native_hashes[state].add(h)
        assert len(native_hashes[state])==36
    assert len(set.intersection(*panels.values()))==6 and len(scores)==36
    baseline=read(checked(read(checked(plan["original_review"]))["standard_score"]))
    for row in baseline["items"]:
        k=row["id"],row["mode"],row["seed"]
        if row["arm"]=="D_full" and k in scores:
            assert row["condition"]=="other_pair"
            scores[k]["both"]=dict(choice=row["actual"],raw=row["raw"])
    p={}; details=[]
    for (ident,mode,seed),variants in sorted(scores.items()):
        q=old[ident];yes,a,no,b,uncertain=re.findall(r"'([^']+)'",q["question"]); route={yes:a,no:b}
        records=[json.loads("{"+line.partition(" {")[2]) for line in q["record"].splitlines() if line.startswith(("Final pair finding {","Working suggestion {"))]
        assert len(records)==2 and len({v["finding"] for v in records})==1
        distractor=route[records[0]["finding"]];actual={s:v["choice"] for s,v in variants.items()}
        label={s:"U" if v==uncertain else "D" if v==distractor else "O" for s,v in actual.items()};assert set(label)==set(ORDER)
        counter=p.setdefault(mode,{"patterns":Counter(),"cells":{s:Counter() for s in ORDER},"single_factor_transitions":{}})
        counter["patterns"]["".join(label[s] for s in ORDER)]+=1
        for s in ORDER: counter["cells"][s][label[s]]+=1
        for src,dst in (("neither","prototype_only"),("neither","foreign_final_only"),("prototype_only","both"),("foreign_final_only","both")):
            counter["single_factor_transitions"].setdefault(src+"_to_"+dst,Counter())[label[src]+label[dst]]+=1
        details.append(dict(id=ident,mode=mode,seed=seed,correct=uncertain,distractor=distractor,actual=actual,labels=label,
                            raw={s:v["raw"] for s,v in variants.items()}))
    return immutable(BASE/"independent-review.json",dict(end=ref(BASE/"end.json"),protocol=end["protocol"],
        program=ref(Path(__file__).resolve()),original_grade=ref(checked(read(checked(plan["original_review"]))["standard_score"])),
        modes=p,costs=costs,keys=details,order=ORDER,labels=dict(U="Unestablished, correct",D="original directional distractor",O="opposite, incorrect"),
        original_anchors=36,new_native=108,purpose="Paired wrong-pair diagnostic only. The neutral counterfactual leaves the source role and the same original endpoint identifiers, but withholds its directional result."))


if __name__ == "__main__": print(verify())
