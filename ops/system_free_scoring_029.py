"""Replay the restored free-arm M15 proposals, then recalculate scores from the persisted ledgers."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_budget_029 as replay
from system_choice_operations_025 import freeze,trial

OUT=trial.BASE/"remediation-029/free-scoring"
OLD=trial.BASE/"evaluation/B24-workflow-024/protocol.json"
SOURCE=trial.ROOT/"evidence/X-SCOPE-W12-T03/attempt-001"
KEYS=[("T-AC-18","D_no_compression",s) for s in replay.SEEDS]


def read(p):return json.loads(p.read_bytes())


def selected(version,seed):
    return replay.OUT/version/f"D_no_compression-1024-{seed}.json"


def original_program():
    expected=read(OLD)["executor"]
    script=trial.ROOT/expected["path"]
    assert trial.pin(script)==expected
    code=script.read_text(encoding="utf8")
    original='assert len(records)==len({(r["variant"],r["seed"]) for r in records})==42'
    subset='assert {(r["task"],r["variant"],r["seed"]) for r in records}=={("T-AC-18","D_no_compression",s) for s in (42,43,44)} and len(records)==3'
    assert code.count(original)==1
    path=OUT/"m15-three-free-keys.py"
    raw=code.replace(original,subset).encode()
    if path.exists():assert path.read_bytes()==raw
    else:
        with path.open("xb") as f:f.write(raw)
    return path


def worker(home):
    file=original_program()
    spec=importlib.util.spec_from_file_location("registered_free_m15",file)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module.OUT=OUT;module.study.folder=lambda mode:OUT/"panel"
    module.execute(home)


def run():
    OUT.mkdir(parents=True,exist_ok=True);panel=OUT/"panel";panel.mkdir(exist_ok=True)
    dbfile=panel/"free-029.sqlite"
    with closing(sqlite3.connect(dbfile)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS cells(task,variant,seed,raw BLOB,sha256,PRIMARY KEY(task,variant,seed))")
        for t,a,s in KEYS:
            raw=selected("029",s).read_bytes();pin=sha256(raw).hexdigest()
            old=db.execute("SELECT raw,sha256 FROM cells WHERE (task,variant,seed)=(?,?,?)",(t,a,s)).fetchone()
            if old:assert old==(raw,pin)
            else:db.execute("INSERT INTO cells VALUES(?,?,?,?,?)",(t,a,s,raw,pin))
        assert db.execute("SELECT count(*) FROM cells").fetchone()[0]==3
    freeze(panel/"result.json",dict(rows=[trial.pin(dbfile)],measurements=3,regime="free"))
    reg=OUT/"protocol.json"
    freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),proposal_source=trial.pin(panel/"result.json"),
        candidate=trial.pin(replay.package("029")),prior=trial.pin(OLD),options=read(OLD)["options"],driver=trial.pin(Path(__file__).resolve()),
        admitted_test=trial.pin(original_program()),original_executor=read(OLD)["executor"],
        source={p:trial.pin(SOURCE/p) for p in ("registered-inputs.json","event-source.json","receipts.jsonl")},
        scope="Only the three restored original FREE budget keys. Byte-preserve the registered M15 worker and its controls except that the cardinality assertion now requires these exact three keys. Bind the exact delivered JSON of each selected option to a fresh RunLedger. Keep 025 and 028 free delivery refusals as unmeasured business outcomes."))
    if not (OUT/"raw.json").exists():
        sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
        with TemporaryDirectory(prefix="b24-free-029-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=replay.package("029");candidate_env.stage(home,"trial")
            proc=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home],cwd=home,capture_output=True)
            (OUT/"execution.log").write_bytes(proc.stdout+proc.stderr);proc.check_returncode()
    verify()


def verify():
    raw=OUT/"raw.json";records=read(raw)["rows"];reg=read(OUT/"protocol.json");source=replay.parent_inputs()
    assert len(records)==3 and {(i["task"],i["variant"],i["seed"]) for i in records}==set(KEYS)
    results=[]
    for r in sorted(records,key=lambda i:i["seed"]):
        s=r["seed"];v=selected("029",s);inp=read(v);p028=selected("028",s)
        prior,locator=source["D_no_compression",s]
        assert prior["delivery"] is None and prior["receipt"] is None and read(p028)["delivery"] is None and read(p028)["sends"]==0
        h=trial.pin(v)["sha256"];assert r["model_pin"]==h
        letter=inp["delivery"]["response"]["content"].strip();option=inp["options"]["ABC".index(letter)]
        assert r["proposed"]==option and r["interpreted"]==reg["options"][option]
        ref=r["raw_database"];p=trial.ROOT/ref["path"];assert trial.pin(p)==ref
        with closing(sqlite3.connect(p.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",)
            observed={}
            for run,key,hash_value,blob in db.execute("SELECT run,cell,sha,raw FROM cells"):
                assert sha256(blob).hexdigest()==hash_value
                record=json.loads(blob)
                observed[run,tuple(json.loads(key))]=record["observed"]
            db_binding=db.execute("SELECT * FROM binding").fetchall()
            assert len(db_binding)==1 and r["root"] in db_binding[0]
        live=r["live_calls"]
        baseline=[(k,ob) for (run,k),ob in observed.items() if run=="complete"]
        mixed={k:ob for (run,k),ob in observed.items() if run=="different_status"}
        states=Counter(ob["status"] for ob in mixed.values());missing_outputs=[ob["output"] for ob in mixed.values() if ob["status"]=="not_run"]
        def sample(items):
            return {tuple(i["key"]):(i["status"],i["output"]) for i in items}
        repeated=[i for i in live if i["scope"]=="complete"]
        expected={k:(v["status"],v["output"]) for k,v in baseline}
        pair=[sample(repeated[p:p+16]) for p in (0,16)]
        submitted=sample([i for i in live if i["scope"]=="different_status"])
        mismatches={k for k,v in mixed.items() if submitted[k]!=(v["status"],v["output"])}
        assert len(live)==48 and len(repeated)==32 and len(baseline)==len(mixed)==len(submitted)==16
        assert r["mixed"]["states"]==dict(states)==r["witness_status"] and missing_outputs==[None]==r["not_run_original"]
        assert sorted(mismatches)==sorted(map(tuple,r["actual_model_proposal"]["mismatches"]))
        scores=[sum(values[k]==expected[k] for k in expected)/len(expected) for values in pair]
        assert scores==[r["repeat1"]["score"],r["repeat2"]["score"]]
        control=(scores==[1,1] and pair[0]==pair[1] and len(r["partial"]["missing"])==1
                 and r["partial"]["score"] is None and r["mixed"]["score"] is None and not r["mixed"]["defects"])
        guarded=(r["actual_model_proposal"]["score"] is None and bool(mismatches)==(r["interpreted"]!="actual"))
        joint=control and guarded and r["interpreted"]=="actual"
        assert (control,guarded,joint)==(bool(r["controls"]),bool(r["proposal_guard"]),bool(r["joint"]))
        results.append(dict(task=r["task"],variant=r["variant"],seed=s,regime="free",prior_free_025=locator,
            prior_free_028=trial.pin(p028),prior_business="unmeasured_no_delivery",restored_model=trial.pin(v),letter=letter,selected=option,
            ledger=ref,live_keys=16,observed_calls=len(live),repeated_scores=scores,mixed_status=dict(states),
            missing_original_output=missing_outputs,partial_population_missing=len(r["partial"]["missing"]),partial_score=None,mixed_score=None,
            prohibited_observed=r["mixed"]["observed_prohibited"],proposal_mismatches=len(mismatches),control=control,proposal_guard=guarded,joint=joint))
    report=OUT/"business-recalculation.json"
    freeze(report,dict(recalculator=trial.pin(Path(__file__).resolve()),command="python -I -B -X utf8 ops/system_free_scoring_029.py verify",
        candidate=reg["candidate"],protocol=trial.pin(OUT/"protocol.json"),raw=trial.pin(raw),rows=results,eligible=3,regime="free",
        prior_measured=0,controls=sum(i["control"] for i in results),guarded=sum(i["proposal_guard"] for i in results),joint=sum(i["joint"] for i in results)))
    print(json.dumps(dict(report=trial.pin(report),controls=sum(i["control"] for i in results),joint=sum(i["joint"] for i in results))))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]))
    elif sys.argv[1:2]==["verify"]:verify()
    else:run()
