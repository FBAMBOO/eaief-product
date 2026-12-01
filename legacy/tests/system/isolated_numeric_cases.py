"""Independent synthetic system observations for frozen AC01 and AC09 scenarios."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"integrations/20261130/analysis-workspace"))
import analysis as workspace
clean_validation = runpy.run_path(str(workspace.CASES/"run.py"))["clean_validation"]


def read(path):
    return json.loads(path.read_bytes())


def filehash(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, data):
    with path.open("x",encoding="utf8",newline="\n") as stream:
        json.dump(data,stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write("\n")


class OntologyProbe:
    def __init__(self):
        self.events = []
    def __getattr__(self, field):
        self.events.append(field)
        raise AssertionError("Unexpected ontology adapter access: "+field)


def direct_daily(path):
    """Read independent raw fact sets via UNION; never use the analytic plan or its grouping."""
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return [list(r) for r in db.execute("""WITH facts(emp,day,u,h) AS (
          SELECT employee_id,work_date,units,0.0 FROM work_fact WHERE work_mode='production'
          UNION ALL SELECT employee_id,work_date,0,hours FROM time_fact WHERE work_mode='production')
          SELECT f.emp,f.day,d.team,sum(u),sum(h) FROM facts f JOIN employee_dim d ON f.emp=d.employee_id
            AND f.day>=d.valid_from AND f.day<d.valid_until WHERE substr(f.day,1,7) IN ('2026-10','2026-11')
            AND substr(f.day,-2)<='20' GROUP BY f.emp,f.day,d.team ORDER BY 1,2,3""")]


def groups(daily):
    result={}
    for _,day,team,units,hours in daily:
        pair=result.setdefault((day[:7],team),[0,0])
        pair[0]+=units
        pair[1]+=hours
    return [[month,team,u,h,u/h] for (month,team),(u,h) in sorted(result.items())]


def main(ac, out):
    assert ac in ("AC01","AC09")
    cards=workspace.INPUTS/"F11/tests/acceptance_tests.json"
    cases={r["id"]:r for r in read(cards) if r["id"].startswith("T-"+ac+"-")}
    out.mkdir(parents=True,exist_ok=False)
    write(out/"frozen.json",dict(source=filehash(cards),cases=cases,fixture=filehash(workspace.INPUTS/"F11/input_v1/pilot/actual_run.json")))
    events=[]
    def monitor(event,args):
        if event=="subprocess.Popen":
            command = args[1] if isinstance(args[1],str) else " ".join(map(str,args[1]))
            if "adapters/analytics/native.py" in command.replace(chr(92),"/"):
                events.append("native-query")
    sys.addaudithook(monitor)
    with TemporaryDirectory(prefix="eaief-frozen-"+ac+"-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp)
        src=home/"sources"
        subprocess.run([str(workspace.NATIVE),"-I","-B",str(ROOT/"tests/analytics/source_cases.py"),str(workspace.INPUTS),str(src),"sqlite"],check=True)
        gold=[[r[k] for k in ("month","team","units","hours","productivity")] for r in read(workspace.INPUTS/"F11/input_v1/pilot/actual_run.json")["query_rows"]]
        clean=src/"clean.db"
        daily=direct_daily(clean)
        physical=groups(daily)
        assert physical==gold
        result={}
        def record(letter, observed):
            key="T-"+ac+"-"+letter
            case=cases[key]
            payload=dict(test_id=key,title=case["title"],frozen_assertions=case["assertions"],
                         state="observed_local_synthetic",observed=observed)
            write(out/(key+".json"),payload)
            result[key]=filehash(out/(key+".json"))
        def query(auth, name, run, verify=False):
            def validate(env, plan, actual):
                return clean_validation(workspace.INPUTS,workspace.PG,home/("m09-"+run),env,plan,run,actual["rows"],gold,physical)
            return workspace.query_source(auth,src/(name+".db"),20,home/("work-"+run),"matched-efficiency",
                                          validation=validate if verify else None)
        def rates(data):
            a=data["analysis"]
            assert [*a["rates"],a["within"],a["mix"],a["causal"]]==[6,4,-1,-1,False]
        def grants(observer):
            return observer.execute("""SELECT entity_id,revision,source_digest,authorized,attested FROM eaief_catalog.source_evidence
                                       WHERE tenant='site_east' AND source_key='file' ORDER BY 1,2""").fetchall()
        if ac=="AC01":
            for letter in "PNR":
                probe=OntologyProbe()
                with workspace.metric_catalog(home/letter,workspace.METRIC,probe) as (auth,admin,observer):
                    initial=grants(observer)
                    def withdraw():
                        admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND source_key='file' AND entity_id='metric-catalog'")
                    if letter=="N":
                        # Delete the registered SIM metric revision from its *physical* source before the request.
                        admin.execute("DELETE FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND source_key='file' AND entity_id='metric-catalog'")
                    current=grants(observer)
                    count=len(events)
                    first=query(auth,"clean",letter+"1",verify=letter!="N")
                    first_count=len(events)-count
                    observed=dict(source_before=initial,source_at_request=current,first=first,first_business_queries=first_count,
                                  ontology_access=probe.events)
                    if letter=="N":
                        assert current==[] and first["state"]=="blocked" and first["gap"]=="metric-definition" and first_count==0
                    else:
                        assert (first["state"], first["query"]["rows"]==gold, first_count)==("ok",True,1), (first["state"], first["query"]["rows"], first_count)
                        rates(first)
                        observed["physical_daily"]=daily
                    if letter=="R":
                        again=query(auth,"clean","same-snapshot")
                        assert again["query"]["rows"]==first["query"]["rows"] and again["query"]["watermark"]==first["query"]["watermark"]
                        withdraw()
                        count=len(events)
                        stopped=query(auth,"clean","R3")
                        assert stopped["state"]=="blocked" and len(events)==count
                        observed.update(repeat=again,after=stopped,source_after=grants(observer),after_business_queries=len(events)-count)
                    assert probe.events==[] and first["metric_observation"]["probes"]==[]
                    record(letter,observed)
        else:
            for name,parent in (("day21","clean"),("swapped21","relabeled")):
                with closing(sqlite3.connect((src/(parent+".db")).as_uri()+"?mode=ro",uri=True)) as db, closing(sqlite3.connect(src/(name+".db"))) as changed,changed:
                    db.backup(changed)
                    changed.execute("INSERT INTO work_fact VALUES('w-after-cutoff','e1','2026-11-21','production',113)")
                    changed.execute("INSERT INTO time_fact VALUES('t-after-cutoff','e1','2026-11-21','production',9.5)")
            with closing(sqlite3.connect(clean.as_uri()+"?mode=ro",uri=True)) as db:
                fanout=db.execute("""SELECT count(*),sum(w.units),sum(t.hours) FROM work_fact w JOIN time_fact t
                      ON w.employee_id=t.employee_id AND w.work_date=t.work_date
                      WHERE w.work_mode='production' AND t.work_mode='production'""").fetchone()
            assert fanout[1]>sum(r[2] for r in gold) and fanout[2]>sum(r[3] for r in gold)
            with workspace.metric_catalog(home/"catalog",workspace.METRIC) as (auth,_,observer):
                good=query(auth,"clean","positive",True)
                rates(good)
                assert good["state"]=="ok" and good["query"]["rows"]==physical
                missing=query(auth,"missing","missing")
                overlap=query(auth,"scd","overlap")
                assert all(item["state"]=="gap" and item["query"]["rows"]==[] for item in (missing,overlap))
                record("P",dict(positive=good,source_daily=daily,source_keyed=physical,source_catalog=grants(observer),
                                naive_fact_join_count_units_hours=fanout,missing_time=missing,overlapping_scd=overlap))
                changed=query(auth,"relabeled","swapped",True)
                limited=query(auth,"day21","day21",True)
                assert changed["state"]=="reconciliation_failed" and "analysis" not in changed and limited["query"]["rows"]==gold
                bad={name:query(auth,name,"negative-"+name) for name in ("null","zero","duplicate","scd")}
                assert all(v["state"]=="gap" and v["query"]["rows"]==[] for v in bad.values())
                record("N",dict(swapped=changed,day21=limited,invalid=bad,fanout_probe=fanout,
                                keyed_reference=physical,matched_day_range=[1,20]))
                combined=query(auth,"swapped21","combined",True)
                native_changed=direct_daily(src/"swapped21.db")
                with closing(sqlite3.connect((src/"swapped21.db").as_uri()+"?mode=ro",uri=True)) as control:
                    injected=control.execute("SELECT work_date,units FROM work_fact WHERE work_id='w-after-cutoff'").fetchone()
                    time_row=control.execute("SELECT work_date,hours FROM time_fact WHERE time_id='t-after-cutoff'").fetchone()
                assert combined["state"]=="reconciliation_failed" and "analysis" not in combined
                assert combined["query"]["rows"]==groups(native_changed)==changed["query"]["rows"]!=gold
                assert sum(r[2] for r in gold)==sum(r[2] for r in combined["query"]["rows"])
                record("R",dict(changed=combined,source_daily=native_changed,initial_daily=daily,
                                rows_after_cutoff=[injected,time_row],keyed_reference=physical))
    assert len(result)==3
    write(out/"manifest.json",dict(time_utc=datetime.now(timezone.utc).isoformat(),raw=result,stage="isolated synthetic engineering",
                                   source_script=filehash(Path(__file__)),workspace_script=filehash(Path(workspace.__file__)),
                                   native_subprocesses=len(events),formal_acceptance=None,
                                   pending="Independent formal evaluation. AC09 additionally requires actual enterprise SIT and approved owner gold."))
    print(ac, len(result), "system scenarios")


if __name__=="__main__":
    main(sys.argv[1],Path(sys.argv[2]).resolve())
