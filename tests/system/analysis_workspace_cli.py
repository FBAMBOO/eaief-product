"""Reopen the normal analysis CLI on brand-new local business data and retained freeze boundaries."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT/"integrations/20261130/analysis-workspace/analysis.py"


def main(out):
    out.mkdir(parents=True,exist_ok=False)
    def run(args, expected):
        response = subprocess.run([sys.executable,"-I","-B","-X","utf8",str(ENTRY),*map(str,args)],
                                  capture_output=True,timeout=130)
        if response.returncode != expected:
            raise ValueError(response.stderr.decode("utf8",errors="replace"))
        return json.loads(response.stdout)
    with TemporaryDirectory(prefix="eaief-analysis-cli-",ignore_cleanup_errors=True) as temp:
        home = Path(temp)/"new-example"
        run(["example",home],0)
        with closing(sqlite3.connect(home/"facts.sqlite")) as db,db:
            db.execute("UPDATE work_fact SET units=units*3 WHERE work_mode='production' AND work_date LIKE '2026-11-%'")
        metric = run(["productivity","--database",home/"facts.sqlite","--metric-catalog",home/"metric.json","--cutoff",20],0)
        assert metric["analysis"]["rates"]==[6,12] and not metric["analysis"]["causal"]
        (home/"missing.json").write_text("null","utf8")
        blocked = run(["productivity","--database",home/"unused.sqlite","--metric-catalog",home/"missing.json"],2)
        assert blocked["state"]=="blocked" and not (home/"unused.sqlite").exists()
        record=dict(months=["2029-02","2029-04"],rows=[["2029-02","East",9,3,3],["2029-04","East",10,2,5]])
        (home/"observations.json").write_text(json.dumps(record),"utf8")
        custom=run(["decompose","--observations",home/"observations.json"],0)
        assert custom["analysis"]["rates"]==[3,5] and custom["analysis"]["within"]==2 and custom["analysis"]["mix"]==0
        original=dict(department="Example Unit",term="work intake",valid_from="2031-01-01",valid_until="2032-01-01")
        docs={"rule-A":dict(original,kind="rule",statement="Use the intake register."),
              "exception-A":dict(original,kind="exception",statement="Training requests can use a rehearsal record.")}
        corpus=home/"private.json"
        corpus.write_text(json.dumps({"documents":docs}),"utf8")
        args=["rules","--corpus",corpus,"--department",original["department"],"--term",original["term"],"--as-of","2031-03-01"]
        cited=run(args,0)
        assert cited["current"][0]["statement"]==docs["rule-A"]["statement"] and cited["exceptions"][0]["citation"]["key"]=="exception-A"
        docs["rule-B"]=dict(original,kind="rule",statement="Use a different register.")
        corpus.write_text(json.dumps({"documents":docs}),"utf8")
        conflict=run(args,2)
        assert conflict["status"]=="unresolved" and len(conflict["current"])==2
    evidence=dict(classification="synthetic engineering CLI smoke",entry_sha256=sha256(ENTRY.read_bytes()).hexdigest(),
                  modified_source_rates=metric["analysis"],absent_metric=blocked,new_calendar_months=custom,
                  new_policy_query=cited,overlapping_policy=conflict)
    (out/"observations.json").write_bytes(json.dumps(evidence,indent=2,ensure_ascii=False).encode())
    print("6 CLI invocations passed")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
