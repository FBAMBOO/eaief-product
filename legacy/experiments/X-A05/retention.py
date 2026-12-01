"""Repeat the two sealed hold/restore QA perturbations alongside the signed 13 cases."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time


def run(inputs, out):
    src=inputs/"E3/governance/retention_and_revocation_experiment.py"
    if hashlib.sha256(src.read_bytes()).hexdigest()!="da4da0915d562f3c5986feb8f22f9bdb4814364e5dec3b0c0d6d0ccb5361edd2":
        raise ValueError("retention candidate changed")
    text=src.read_text(encoding="utf-8-sig")
    before='            with closing(sqlite3.connect(root/"snapshot.db")) as old:'
    after='            check("restore_does_not_republish",cache_count("A"),0)'
    if text.count(before)!=1 or text.count(after)!=1: raise ValueError("candidate instrumentation points")
    text=text.replace(before,'''            with db: db.execute("delete from cache where tenant='B' and id=1 and rev=1")
            try:
                with db: db.execute("insert into source values('A',1,7,1,0)")
            except sqlite3.IntegrityError: check("independent_second_active_version",True,True)
            else: raise AssertionError("two active versions")
'''+before)
    text=text.replace(after,after+'\n            check("independent_restore_live_other_key",get("B")[0],"evidence-B")')
    ns={"__name__":"isolated_local_replay"}
    exec(compile(text,str(src),"exec"),ns)
    times=[];batches=[]
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(20):
            p=Path(tmp)/f"retention-{i}.json";start=time.perf_counter_ns()
            ns["main"](p);times.append((time.perf_counter_ns()-start)/1e6)
            observations=json.loads(p.read_bytes())
            assert len(observations["checks"])==15 and all(c["actual"]==c["expected"] for c in observations["checks"])
            batches.append(observations)
    out.write_text(json.dumps(dict(repeats=20,whole_fixture_ms=times,p95_ms=sorted(times)[18],
                        timings_scope="entire local fixture upper-bounds synchronous revoke/read/purge; original snapshot intentionally retained",
                        all_repeats_identical=all(b==batches[0] for b in batches),raw=batches),indent=2),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("inputs",type=Path);p.add_argument("out",type=Path)
    a=p.parse_args();run(a.inputs,a.out)
