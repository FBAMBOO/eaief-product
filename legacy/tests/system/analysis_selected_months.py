"""Exercise typed matched periods using fresh local sources through the public CLI."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[2]
ENTRY=ROOT/"integrations/20261130/analysis-workspace/workspace.py"


def main(out):
    out.mkdir(parents=True,exist_ok=False)
    checks={}
    def invoke(args,expected):
        proc=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(ENTRY),*map(str,args)],capture_output=True,timeout=140)
        if proc.returncode!=expected:
            raise AssertionError((proc.returncode,proc.stdout.decode("utf8")[-750:],proc.stderr.decode("utf8")[-750:]))
        return json.loads(proc.stdout)
    with TemporaryDirectory(prefix="eaief-two-month-tests-",ignore_cleanup_errors=True) as temp:
        home=Path(temp)/"data"
        invoke(["example",home],0)
        base=["productivity","--database",home/"facts.sqlite","--metric-catalog",home/"metric.json"]
        frozen=invoke(base,0)
        selected=invoke([*base,"--months","2026-10","2026-11"],0)
        assert selected["analysis"]==frozen["analysis"] and selected["query"]["rows"]==frozen["query"]["rows"]
        checks["frozen_compatibility"]={k:selected["query"][k] for k in ("sql_sha256","rows","watermark")}
        with closing(sqlite3.connect(home/"facts.sqlite")) as db,db:
            for table in ("work_fact","time_fact","employee_dim"):
                db.execute("DELETE FROM "+table)
            db.execute("INSERT INTO employee_dim VALUES('qa','North','2022-01-01','2030-01-01')")
            for day,mode,u,h in (("2023-12-28","production",14,2),("2023-12-29","production",28,4),
                    ("2023-12-30","production",1000,10),("2024-02-28","production",10,2),
                    ("2024-02-29","production",25,5),("2024-02-29","training",600,11)):
                db.execute("INSERT INTO work_fact VALUES(?,?,?,?,?)",("w-"+day+mode,"qa",day,mode,u))
                db.execute("INSERT INTO time_fact VALUES(?,?,?,?,?)",("t-"+day+mode,"qa",day,mode,h))
        leap=invoke([*base,"--months","2023-12","2024-02","--cutoff",29],0)
        assert leap["query"]["rows"]==[["2023-12","North",42,6,7],["2024-02","North",35,7,5]]
        assert leap["query"]["independent_keyed"]==leap["query"]["rows"] and leap["analysis"]["within"]==-2
        checks["cross_year_includes_leap_day"]=leap
        cutoff=invoke([*base,"--months","2023-12","2024-02","--cutoff",28],0)
        assert cutoff["query"]["rows"]==[["2023-12","North",14,2,7],["2024-02","North",10,2,5]]
        assert cutoff["query"]["watermark"]==leap["query"]["watermark"]
        checks["inclusive_common_cutoff"]=cutoff
        for label,months,day in (("no_months_matched",["2020-01","2020-02"],20),
                    ("only_one_month",["2023-12","2024-01"],29),
                    ("nonleap_february",["2023-02","2024-02"],29),
                    ("month_has_no_day30",["2023-12","2024-02"],30),
                    ("reversed_period",["2024-02","2023-12"],20),
                    ("same_month",["2024-02","2024-02"],20),
                    ("malformed_month",["2023-12","2024-13"],1),
                    ("cutoff_before_start",["2023-12","2024-02"],0)):
            rejected=invoke([*base,"--months",*months,"--cutoff",day],2)
            assert rejected["state"]=="gap" and rejected["rows"]==[] and "analysis" not in rejected
            checks[label]=rejected
        with closing(sqlite3.connect(home/"facts.sqlite")) as db,db:
            db.execute("UPDATE work_fact SET units=30 WHERE work_date='2024-02-29' AND work_mode='production'")
        changed=invoke([*base,"--months","2023-12","2024-02","--cutoff",29],0)
        assert changed["query"]["watermark"]!=leap["query"]["watermark"] and changed["query"]["rows"][1][2]==40
        checks["new_source_watermark"]=changed
        with closing(sqlite3.connect(home/"facts.sqlite")) as db,db:
            db.execute("DELETE FROM time_fact WHERE work_date='2024-02-29' AND work_mode='production'")
        unmatched=invoke([*base,"--months","2023-12","2024-02","--cutoff",29],2)
        assert unmatched["rows"]==[] and unmatched["state"]=="gap"
        checks["unmatched_daily_source"]=unmatched
    manifest=dict(scope="local synthetic ordered calendar months",cli_sha256=sha256(ENTRY.read_bytes()).hexdigest(),
                  tests_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),count=len(checks),observations=checks)
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),"utf8")
    print(len(checks),"passed")


if __name__=="__main__":
    main(Path(sys.argv[1]))
