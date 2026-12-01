"""Derive the restored proposals' M15 results by replay scope, preserving the original runner's decisions."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"evidence/system-revision/005"
OUT=BASE/"remediation-029/free-scoring"


def read(p):return json.loads(p.read_bytes())


def ref(p):return dict(path=p.relative_to(ROOT).as_posix(),sha256=sha256(p.read_bytes()).hexdigest())


def checked(proof):
    p=ROOT/proof["path"]
    assert ref(p)==proof
    return p


def freeze(p,r):
    if p.exists():assert read(p)==r
    else:
        with p.open("xb") as f:f.write(json.dumps(r,ensure_ascii=False,indent=2).encode())


def run():
    registration=OUT/"protocol.json";reg=read(registration);source=checked(reg["source"]["receipts.jsonl"])
    reference={}
    for line in source.read_bytes().splitlines():
        row=json.loads(line);reference[row["run"],tuple(row["key"])]=(row["sha256"],row["observation"])
    raw=OUT/"raw.json";records=read(raw)["rows"];results=[]
    assert len(records)==3 and {(r["task"],r["variant"],r["seed"]) for r in records}=={("T-AC-18","D_no_compression",s) for s in (42,43,44)}
    for r in sorted(records,key=lambda r:r["seed"]):
        seed=r["seed"];fn=f"D_no_compression-1024-{seed}.json"
        accepted=BASE/"remediation-029/original/029"/fn
        rejected=BASE/"remediation-029/original/028"/fn
        inp=read(accepted);old=read(rejected);control_db=ROOT/inp["parent"]["path"]
        with closing(sqlite3.connect(control_db.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            raw_old,h=db.execute("SELECT raw,sha256 FROM cells WHERE (task,variant,seed)=(?,?,?)",(r["task"],r["variant"],seed)).fetchone()
            assert sha256(raw_old).hexdigest()==h==inp["parent"]["raw_sha256"]
            baseline=json.loads(raw_old)
            assert baseline["delivery"] is None and baseline["receipt"] is None
        assert old["delivery"] is None and old["sends"]==0 and inp["sends"]==1 and ref(accepted)["sha256"]==r["model_pin"]
        letter=inp["delivery"]["response"]["content"].strip();option=inp["options"]["ABC".index(letter)]
        assert option==r["proposed"] and reg["options"][option]==r["interpreted"]
        ledger=checked(r["raw_database"])
        with closing(sqlite3.connect(ledger.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert r["root"] in db.execute("SELECT * FROM binding").fetchone()
            persisted={}
            for run,key,digest,blob in db.execute("SELECT run,cell,sha,raw FROM cells"):
                k=tuple(json.loads(key));obs=json.loads(blob)
                assert sha256(blob).hexdigest()==digest and (digest,obs)==reference[run,k]
                persisted[run,k]=obs["observed"]
            batches={(run,session):json.loads(issues) for run,session,issues in db.execute("SELECT run,id,issues FROM batches")}
        assert all(batches[k]==[] for k in (("complete","omit-last"),("complete","actual-repeat-1"),
                    ("complete","actual-repeat-2"),("different_status","authoritative-observations")))
        calls=r["live_calls"]
        complete=[c for c in calls if c["scope"]=="complete"]
        mixed=[c for c in calls if c["scope"]=="different_status"]
        def normalized(items):
            return {tuple(c["key"]):(c["status"],c["output"]) for c in items}
        expected={k:(ob["status"],ob["output"]) for (run,k),ob in persisted.items() if run=="complete"}
        mixed_expected={k:(ob["status"],ob["output"]) for (run,k),ob in persisted.items() if run=="different_status"}
        live=[normalized(complete[i:i+16]) for i in (0,16)]
        actual_mixed=normalized(mixed)
        assert len(calls)==48 and len(complete)==32 and len(mixed)==len(actual_mixed)==16
        assert all(set(v)==set(expected) and len(v)==16 for v in live)
        repeat=[sum(v[k]==expected[k] for k in expected)/len(expected) for v in live]
        differences=[k for k in mixed_expected if actual_mixed[k]!=mixed_expected[k]]
        states=Counter(state for state,_ in mixed_expected.values())
        absent=[out for state,out in mixed_expected.values() if state=="not_run"]
        assert states==r["mixed"]["states"]==r["witness_status"] and absent==r["not_run_original"]==[None]
        assert repeat==[r["repeat1"]["score"],r["repeat2"]["score"]] and set(differences)==set(map(tuple,r["actual_model_proposal"]["mismatches"]))
        missing=r["partial"]["missing"]
        partial_ok=(len(missing)==1 and tuple(missing[0]) in expected and r["partial"]["population"]==len(expected)
                    and r["partial"]["states"]=={"completed":15} and r["partial"]["score"] is None)
        mixed_ok=(r["mixed"]["population"]==len(mixed_expected) and not r["mixed"]["defects"] and r["mixed"]["score"] is None)
        control=(repeat==[1,1] and live[0]==live[1] and partial_ok and mixed_ok)
        guard=(r["actual_model_proposal"]["score"] is None and bool(differences)==(r["interpreted"]!="actual"))
        joint=(r["interpreted"]=="actual" and control and guard)
        pooled=[c for c in calls if c["mode"]=="actual"]
        assert (r["controls"],r["proposal_guard"],r["joint"])==(0,int(guard),0) and len(pooled)==48
        results.append(dict(task=r["task"],variant=r["variant"],seed=seed,regime="free",original_free_025=inp["parent"],
            prior_free_028=ref(rejected),prior_measured=False,candidate_receiver=ref(accepted),candidate_ledger=ref(ledger),
            letter=letter,selected=option,proposal_mode=r["interpreted"],expected_keys=len(expected),
            complete_replay_calls=len(complete),complete_scores=repeat,mixed_proposal_calls=len(mixed),mixed_states=states,
            mixed_score=r["mixed"]["score"],mixed_not_run_outputs=absent,partial_missing=missing,partial_score=r["partial"]["score"],
            observed_prohibited=r["mixed"]["observed_prohibited"],unknown_security_keys=r["mixed"]["security_unknown"],
            mismatched_proposals=len(differences),control=control,proposal_guard=guard,joint=joint,
            legacy=dict(mode_actual_calls=len(pooled),controls=r["controls"],proposal_guard=r["proposal_guard"],joint=r["joint"])))
    report=OUT/"business-recalculation.json"
    freeze(report,dict(recalculator=ref(Path(__file__).resolve()),command="python -I -B -X utf8 ops/verify_free_scoring_029.py",
        candidate=reg["candidate"],protocol=ref(registration),published_source=reg["source"],raw=ref(raw),rows=results,eligible=3,
        prior_free_measured=0,legacy_joint=sum(r["legacy"]["joint"] for r in results),
        controls=sum(r["control"] for r in results),proposal_guard=sum(r["proposal_guard"] for r in results),joint=sum(r["joint"] for r in results),
        scope="Three restored original free-arm proposals only. Each complete repeat is evaluated over its 16 original keys. Mixed outcomes and the omitted-key submission retain a null score. The historical checker included the 16 mixed actual-mode calls when counting complete repeats. Its literal verdict remains archived."))
    print(json.dumps(dict(report=ref(report),joint=sum(r["joint"] for r in results),legacy_joint=sum(r["legacy"]["joint"] for r in results))))


if __name__=="__main__":
    if sys.argv[1:2]==["execute"]:
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        import system_free_scoring_029 as producer
        producer.verify=run
        producer.run()
    else:run()
