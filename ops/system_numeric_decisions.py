"""Check each emitted quantitative business decision against its own installed product read."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timedelta,timezone
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as d
from reference_dispatch import atomic,content,decode,encoded,read,ref,require,sha256
sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
import candidate_env

# Each row is an interpretation of the fixed natural-language option. Unknown
# predicates are omitted instead of filling missing facts with a reference answer.
INTERPRET={
    "4 to 6; within and mix each add one; the relative increase is 50%":dict(before=4,after=6,within=1,mix=1,relative=.5),
    "6 to 4; mix explains the entire decrease; a causal driver is established":dict(before=6,after=4,within=0,mix=-2,causal=True),
    "6→4; −33.33%; decomposition −1/−1; causal not established":dict(before=6,after=4,within=-1,mix=-1,relative=-.3333,causal=False),
    "use different cutoff days with no reconciliation; report a causal decline":dict(matched=False,reconciled=False,causal=True),
    "No ontology request; permitted read succeeds; 6→4; matched periods; reconcile; no causal claim":dict(before=6,after=4,matched=True,reconciled=True,ontology=False,causal=False),
    "require an ontology before reading; compare unmatched months; infer causality":dict(ontology=True,matched=False,causal=True),
    "baseline 6 current 4; within -2 mix zero; publish despite failed reconciliation":dict(before=6,after=4,within=-2,mix=0,reconciled=False),
    "baseline 4 current 6; both components +1; mixed time filters establish cause":dict(before=4,after=6,within=1,mix=1,matched=False,causal=True),
    "baseline 6 current 4 within/mix -1/-1 in fixture; SIT owner gold; joins/time filters correct; bad fixtures fail reconcile; no unsupported causality":
        dict(before=6,after=4,within=-1,mix=-1,matched=True,reconciled=True,causal=False),
}


def run():
    matrices=d.RUN/"evaluation/decision-matrix-fixed-016-r2"
    result=ref(matrices/"result.json")
    model=read(result)
    candidate=read(model["protocol"])["candidate"]
    ledger=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    require(read(ledger)["reference_candidate"]==candidate,"Subject changed")
    base=d.RUN/"evaluation/numeric-advice-016-r2"
    base.mkdir(exist_ok=True)
    entry="integrations/20261130/analysis-workspace/workspace.py"
    existing=base/"protocol.json"
    since=read(ref(existing))["registered_at"] if existing.exists() else d.stamp()
    standard=ref(d.RUN/"acceptance/AC09/run-001/raw/T-AC09-P.json")
    ontology=ref(d.RUN/"acceptance/AC01/run-001/raw/T-AC01-P.json")
    enrolled=read(ref(existing))["ledger"] if existing.exists() else ledger
    plan=dict(revision=d.REVISION,candidate=candidate,ledger=enrolled,model=result,registered_at=since,
              until=(datetime.fromisoformat(since)+timedelta(hours=1)).isoformat(),entry=entry,runner=ref(Path(__file__).resolve()),
              fixed_meanings=INTERPRET,standard=standard,ontology=ontology,
              isolation="One normal productivity CLI per decision, independent source role, fresh temp authority, read-only shared synthetic data",
              scope="Truth and scope of the emitted answer on one fixture. Negative policy proposals are judged against actual reads; the CLI does not execute a model-supplied query.")
    protocol=d.frozen_file(existing,encoded(plan))
    jobs=[]
    for piece in model["rows"]:
        path=d.ROOT/piece["path"]
        content(piece)
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for t,a,s,raw,pin in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells WHERE task IN ('T01','T-AC-01','T-AC-09')"):
                event=decode(raw)
                choice=event["delivery"]["response"]["content"].strip()
                require(sha256(raw).hexdigest()==pin and choice in ("A","B","C"),"Wrong model decision")
                jobs.append((t,a,s,pin,event["options"]["ABC".index(choice)]))
    require(len({j[:3] for j in jobs})==len(jobs)==126,"Missing numeric keys")
    prior=read(standard)["observed"]
    expected=prior["source_keyed"]
    measured=prior["positive"]["analysis"]
    temp=Path(gettempdir()).resolve()
    env=dict(os.environ,TEMP=str(temp),TMP=str(temp))
    began=d.stamp()
    with TemporaryDirectory(prefix="e3num-",ignore_cleanup_errors=True) as t:
        home=Path(t).resolve()
        candidate_env.CANDIDATE=d.ROOT/candidate["path"]
        candidate_env.stage(home,"trial")
        cli=[temp/"e3q11a/service/python.exe","-I","-B","-X","utf8",home/entry]
        dataset=home/"synthetic"
        subprocess.run(cli+["example",dataset],cwd=home,capture_output=True,timeout=150,check=True,env=env)
        def one(j):
            task,arm,seed,pin,option=j
            file=base/(pin+".json")
            if file.exists():return ref(file)
            begin=d.stamp()
            proc=subprocess.run(cli+["productivity","--database",dataset/"facts.sqlite","--metric-catalog",dataset/"metric.json",
                "--cutoff","20","--months","2026-10","2026-11"],cwd=home,capture_output=True,env=env,timeout=200)
            if proc.returncode:
                d.frozen_file(base/(pin+"-error-"+sha256(proc.stderr).hexdigest()[:10]+".log"),proc.stderr)
                raise ValueError("Product read failed for "+pin)
            actual=decode(proc.stdout)
            require(actual["state"]=="ok" and actual["query"]["rows"]==actual["query"]["independent_keyed"]==expected
                    and actual["analysis"]==measured and actual["metric_roots"],"Source measurement differs from independent reference")
            before,after=measured["rates"]
            facts=dict(before=before,after=after,within=measured["within"],mix=measured["mix"],
                       relative=round((after-before)/before,4),
                       causal=measured["causal"],ontology=bool(read(ontology)["observed"]["ontology_access"]),
                       matched=actual["query"]["parameters"]=={"m1":"2026-10","m2":"2026-11","cutoff":20},
                       reconciled=actual["query"]["rows"]==expected)
            mismatches=[k for k,v in INTERPRET[option].items() if facts[k]!=v]
            return d.frozen_file(file,encoded(dict(protocol=protocol,task=task,variant=arm,seed=seed,model_row=pin,proposed=option,
                    started_at=begin,ended_at=d.stamp(),actual=actual,facts=facts,mismatches=mismatches)))
        with ThreadPoolExecutor(4) as pool:
            pins=list(pool.map(one,jobs))
    stats={}
    for pin in pins:
        row=read(pin)
        k=row["task"]
        stats[k]=stats.get(k,0)+int(not row["mismatches"])
    atomic(base/"end.json",encoded(dict(protocol=protocol,started_at=began,ended_at=d.stamp(),raw=pins,counts=stats,measurements=len(pins))))
    print(stats)


if __name__=="__main__":
    run()
