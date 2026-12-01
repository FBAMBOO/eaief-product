"""Summarize matched bounded answers after execution, separately from linked business predicates."""
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import trial,freeze


def cells(folder):
    rows={}
    for path in sorted(folder.glob("worker-*.sqlite")):
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for t,a,s,b,h in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells"):
                k=t,a,s
                assert k not in rows and sha256(b).hexdigest()==h
                rows[k]=json.loads(b),h
    return rows


def correct(r,gold):
    model=r["delivery"]
    return bool(model and not model["response"]["truncated"] and model["response"]["content"].strip()==gold)


def run(version):
    root=trial.BASE/("remediation-"+version)/"quality"
    folder=root/"fixed"
    data=cells(folder)
    parent=cells(trial.OLD)
    control=parent if version=="025" else cells(trial.OUT)
    key=trial.BASE/"evaluation/decision-matrix/fixed-answers.json"
    gold=json.loads(key.read_bytes())
    expect={i for i in parent if version=="025" or i[0] in ("T01","T-AC-01","T-AC-09")}
    assert set(data)==expect and len(data)==(1008 if version=="025" else 126)
    totals=Counter();groups=defaultdict(Counter);arms=defaultdict(Counter)
    for k,(r,h) in sorted(data.items()):
        old,oldpin=parent[k];comparison,_=control[k]
        assert oldpin==r["parent_raw_sha256"] and old["options"]==r["options"]==comparison["options"]
        assert old["operations"]==r["operations"] and old["source_pins"]==r["source_pins"]
        assert [d["text"] for d in old["evidence"]]==[d["text"] for d in r["evidence"]]
        from_control=correct(comparison,gold[k[0]][str(k[2])]);to_candidate=correct(r,gold[k[0]][str(k[2])])
        native=r["delivery"];item=dict(eligible=1,control_correct=int(from_control),candidate_correct=int(to_candidate),
            gained=int(to_candidate and not from_control),lost=int(from_control and not to_candidate),
            native_delivered=int(bool(native)),missing=int(not native))
        if native:
            body=r["receipt"]["body"]
            assert r["receipt"]["sha256"]==native["body_sha256"] and body["seed"]==k[2]
            assert len(body["prompt"])+body["n_predict"]<=1024 and native["response"]["tokens_predicted"]<=2
            for field in ("n_predict","grammar","temperature","stop","seed"):
                assert body[field]==old["receipt"]["body"][field]
        if version=="026":
            derived=[line.split(": ",1)[1] for line in r["prompt"].splitlines() if line.startswith("Registered group-rate calculation: ")]
            allowed="validation:typed-packet" in r["operations"]
            assert len(derived)==int(allowed)
            if not allowed:
                assert r["prompt"]==comparison["prompt"]
            else:
                obs=json.loads(derived[0])
                item["derived_"+obs["status"]]=1
                if obs["status"]=="verified":
                    op=root/"business"/k[0]/(h+".json")
                    observed=json.loads(op.read_bytes())
                    if observed["returncode"]==0:
                        from fractions import Fraction
                        f=observed["facts"]
                        assert all(Fraction(obs[field])==Fraction(f[actual]) for field,actual in
                                   (("baseline","before"),("current","after"),("within","within"),("mix","mix")))
                        item["derived_facts_agreed_with_native_rate_read"]=1
        for counter in (totals,groups[k[0]],arms[k[1]]):counter.update(item)
    result=dict(candidate=trial.pin(trial.BASE/("release-"+version)/"candidate/EAIEF-REF.zip"),
        protocol=trial.pin(folder/"protocol.json"),gold=trial.pin(key),scorer=trial.pin(Path(__file__).resolve()),
        comparator="024" if version=="025" else "025",rows=[trial.pin(p) for p in sorted(folder.glob("worker-*.sqlite"))],
        totals=dict(totals),by_task=groups,by_arm=arms,scope="Native fixed-choice only; business requires per-key current product effects.")
    freeze(folder/"outcomes.json",result)
    print(dict(totals))


if __name__=="__main__":run(sys.argv[1])
