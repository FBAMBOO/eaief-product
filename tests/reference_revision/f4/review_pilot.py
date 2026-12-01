"""Read each native source and check scoped CLI responses against the separately presealed pilot gold."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from observe import ROOT,src,digest,load,now,write

def review(pilot,withdraw,candidate,out):
    gold_path=pilot.parent/"f3-independent-seal-001/gold.json"
    gold=load(gold_path);protocol=load(pilot/"protocol.json");audit=load(pilot/"audit.json");w=load(withdraw)
    assert digest(candidate)==protocol["candidate_sha256"]==w["candidate_sha256"]
    assert protocol["independent_gold_sha256"]==digest(gold_path) and gold["fixture_sha256"]==digest(ROOT/"tests/reference_revision/pilot-fixture.json")
    assert gold["sealed_at"]<protocol["begins"]<=audit["opened"]<audit["closed"]<=protocol["ends"]
    assert audit["source_before"]==audit["source_after"] and all(digest(pilot/n)==h for n,h in audit["source_before"].items())
    e={q["label"]:q for q in audit["events"]}
    assert len(e)==11 and set(e)==set(protocol["operations"])
    for name,q in e.items():
        assert protocol["begins"]<=q["began"]<=q["ended"]<=protocol["ends"] and digest(pilot/(name+".json"))==q["response_sha256"]
    for name in ("source.sqlite","restored.sqlite"):
        with closing(sqlite3.connect((pilot/name).as_uri()+"?mode=ro&immutable=1",uri=True)) as c:
            data={}
            for table,value in (("work_fact","units"),("time_fact","hours")):
                rows=c.execute("SELECT substr(f.work_date,1,7),e.team,SUM(f."+value+") FROM "+table+" f JOIN employee_dim e ON e.employee_id=f.employee_id AND f.work_date>=e.valid_from AND f.work_date<e.valid_until WHERE f.work_mode='production' AND f.work_date>='2028-02-01' AND f.work_date<'2028-04-01' AND CAST(substr(f.work_date,9,2) AS INT)<=29 GROUP BY 1,2 ORDER BY 1,2").fetchall()
                data[table]={(m,t):v for m,t,v in rows}
            assert data["work_fact"].keys()==data["time_fact"].keys()
            assert [[m,t,n,data["time_fact"][m,t],n/data["time_fact"][m,t]] for (m,t),n in data["work_fact"].items()]==gold["groups"]
    for label in ("productivity","restore"):
        r=load(pilot/(label+".json"))
        assert r["analysis"]["rates"]==gold["rates"] and r["query"]["rows"]==gold["groups"] and not r["analysis"]["causal"]
        assert r["metric_profile"]["months"]==["2028-02","2028-03"] and r["metric_profile"]["cutoff"]==29
    for day,keys in gold["rules"].items():
        r=load(pilot/(day+".json"))
        assert {k:[x["citation"]["key"] for x in r[k]] for k in keys}==keys
    for label,gap in {"wrong-source":"metric-scope","wrong-months":"metric-scope","wrong-watermark":"metric-watermark","empty-catalog":"metric-definition"}.items():
        assert e[label]["returned"]==2 and load(pilot/(label+".json"))=={"state":"blocked","gap":gap}
    assert w["source_sha256"]==digest(pilot/"source.sqlite") and w["original_pilot_protocol_sha256"]==digest(pilot/"protocol.json")
    assert w["authority_before"][0][:-1]==w["authority_after"][0][:-1] and w["authority_before"][0][-1] is True and w["authority_after"][0][-1] is False
    assert w["began"]<w["withdrew"]<=w["independently_observed"] and w["source_changes"]==1 and w["source_opened_after_withdrawal"] is False
    assert w["next_request"]["state"]=="blocked" and not w["next_request"]["metric_observation"]["witnesses"]
    write(out,dict(node="F3",related_nodes=["W12-A01","W12-A09"],reviewer="Codex /root/fullf4",reviewed_at=now(),
          reviewed_subject_sha256=digest(candidate),producer="Codex /root/reftrial",gold_origin=gold["reviewer"],disposition="PASS_REFERENCE_PILOT_TECHNICAL",
          criteria=["Signed-in-scope local candidate and 11 recorded operations within protocol window","Independent presealed gold matches both physical source databases, four groups and two rates",
                    "Policy effective and exception sets on 3 dates","Wrong period, watermark and source rejected","Native source grant withdrawn; next request blocked"],
          evidence=[src(f) for f in (candidate,gold_path,pilot/"protocol.json",pilot/"audit.json",pilot/"source.sqlite",pilot/"restored.sqlite",withdraw)],
          scope="CAP-01/02 named reference engine, local synthetic domain.",formal_gate_signed=False))

if __name__=="__main__":review(*(Path(x).resolve() for x in sys.argv[1:]))
