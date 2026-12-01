"""Verify source-scope admissibility, two independent SQLite aggregations and the actual 029 facts receipts."""
from collections import Counter, defaultdict
from contextlib import closing
from fractions import Fraction
import json
from pathlib import Path
import runpy
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable


def original_sql(reg):
    params={"m1":"2026-10","m2":"2026-11","cutoff":20}
    with closing(runpy.run_path(str(checked(reg["source_fixture"])))["make_db"]()) as db:
        query_rows=[list(r) for r in db.execute(checked(reg["query"]).read_text(encoding="utf8"),params)]
        employee_ranges=list(db.execute("select employee_id,team,valid_from,valid_until from employee_dim"))
        grouped=defaultdict(lambda:[0,0])
        scanned={}
        for pos,(table,column) in enumerate([("work_fact","units"),("time_fact","hours")]):
            daily=defaultdict(int)
            scanned[table]=Counter()
            for who,day,mode,value in db.execute(f"select employee_id,work_date,work_mode,{column} from {table}"):
                scanned[table][mode]+=1
                if mode=="production" and day[:7] in (params["m1"],params["m2"]) and int(day[8:])<=params["cutoff"]:
                    daily[who,day]+=value
            for (who,day),value in daily.items():
                [team]=[t for employee,t,a,b in employee_ranges if employee==who and a<=day<b]
                grouped[day[:7],team][pos]+=value
        independently=[[m,g,u,h,u/h] for (m,g),(u,h) in sorted(grouped.items())]
        assert independently==query_rows
    with connection(checked(reg["source_table"])) as src:
        [(body,sql_hash)]=src.execute("select body,pin from sources where domain='CASE-01' and kind='data' and name='monthly' and environment='SIM' and role='analyst' and live=1").fetchall()
        assert sql_hash==reg["query"]["sha256"] and json.loads(body)==query_rows
    hours=defaultdict(Fraction)
    units=defaultdict(Fraction)
    for (m,g),(u,h) in grouped.items():
        hours[m]+=Fraction(str(h));units[m]+=Fraction(str(u))
    m,n=params["m1"],params["m2"]
    groups={g for p,g in grouped if p==m}
    assert groups=={g for p,g in grouped if p==n}
    rates={k:Fraction(str(u))/Fraction(str(h)) for k,(u,h) in grouped.items()}
    weights={k:Fraction(str(h))/hours[k[0]] for k,(u,h) in grouped.items()}
    within=sum(weights[n,g]*(rates[n,g]-rates[m,g]) for g in groups)
    mix=sum((weights[n,g]-weights[m,g])*rates[m,g] for g in groups)
    before,after=units[m]/hours[m],units[n]/hours[n]
    assert mix+within==after-before
    fields=dict(baseline=before,current=after,delta=after-before,within=within,mix=mix,relative_change=(after-before)/before)
    return dict(parameters=params,raw_records=scanned,group_rows=query_rows,six_fields={k:str(v) for k,v in fields.items()})


def verify():
    folder=OUT.parent/"remediation-029/t01-direct-facts/run-001"
    end=read(folder/"end.json");reg=read(checked(end["registration"]))
    assert reg["registered_at"]<=end["started_at"]<=end["ended_at"] and end["code"]==0
    assert reg["candidate"]["sha256"]=="421411190597f3362740314dfec363d2923e399c210ff903a2609c167c35d063"
    for h in [reg["candidate"],reg["driver"],reg["original_driver"],*end["raw"]]:
        checked(h)
    preceding=read(checked(reg["rate_admission"]))
    assert preceding["sources"]==reg["source_table"] and preceding["source_query"]==reg["query"]
    fixed=load(read(checked(reg["original"]))["rows"])
    fixed={k:v for k,v in fixed.items() if k[0]=="T01"}
    sql=original_sql(reg)
    raw=read(folder/"observations.json")
    actual={(v["task"],v["variant"],v["seed"]):v for v in raw}
    assert len(raw)==len(fixed)==42 and actual.keys()==fixed.keys()
    per_variant=defaultdict(Counter)
    with connection(folder/"contexts.sqlite") as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        contexts={(t,actor,i,r):json.loads(blob) for t,actor,i,r,blob in db.execute("select tenant,actor,id,revision,package from contexts")}
    seen=set()
    for k,row in sorted(actual.items()):
        h,item,_,_=fixed[k];arm=k[1];scope="T01."+arm
        assert h==row["original_model_row"] and item["operations"]==row["operations"] and item["source_pins"]==row["source_pins"]
        if "validation:typed-packet" not in item["operations"]:
            assert row["status"]=="not_dispatched" and "reference" not in row and "receipt" not in row
            assert not any(pkg["task_id"]==scope for pkg in contexts.values())
            per_variant[arm]["not_dispatched"]+=1
            continue
        assert row["published_binding"]==reg["binding"]=={"heading":"CASE-01 monthly","periods":["2026-10","2026-11"],"delivery":"facts"}
        assert row["grant_revision"]==k[2]-40 and row["grant_entity"]=="@context/analyst/"+scope and len(row["grant_sha256"])==64
        assert end["started_at"]<=row["started_at"]<=row["ended_at"]<=end["ended_at"]
        assert row["documents"]==item["evidence"] and len(item["evidence"])==1
        [document]=row["documents"];handle=row["reference"]
        assert document["approved"] and document["tenant"]==handle["tenant"]=="site_east" and document["scope"]==scope
        panel,_=json.JSONDecoder().raw_decode(document["text"].split("CASE-01 monthly ",1)[1])
        assert panel==sql["group_rows"]
        assert reg["query"]["sha256"] in item["source_pins"]
        identity=(document["tenant"],"analyst",handle["id"],handle["revision"])
        assert identity not in seen
        seen.add(identity);pkg=contexts[identity]
        assert pkg["scope"]["domains"]==[scope] and pkg["scope"]["environment"]=="SIM" and pkg["task_id"]==scope
        assert pkg["information_refs"]==[document["source_ref"]] and pkg["evidence_refs"]==[document["evidence_ref"]]
        assert pkg["snapshot_vector"][0]["watermark"]==document["source_snapshot"]
        out=row["receipt"];facts=out["response"]["facts"]
        assert out["status"]==row["status"]==facts["status"]=="verified" and facts["periods"]==reg["binding"]["periods"]
        assert facts==row["reopened_comparison"]==out["rate_comparison"] and {k:facts[k] for k in sql["six_fields"]}==sql["six_fields"]
        assert facts["witnesses"]==[dict(source=document["source_ref"],evidence=document["evidence_ref"],snapshot=document["source_snapshot"])]
        assert out["destination_contacted"] is False and out["body_sha256"] is None
        assert out["input_tokens"]==out["output_cap"]==out["cost_minor_units"]==row["receiver_count"]==0
        per_variant[arm]["verified"]+=1
    assert seen==set(contexts) and len(seen)==27 and len(per_variant)==14
    return immutable(OUT.parent/"remediation-029/review/t01-direct-facts.json",dict(program=ref(Path(__file__).resolve()),
        candidate=reg["candidate"],registration=end["registration"],complete=ref(folder/"end.json"),
        actual=ref(folder/"observations.json"),context_store=ref(folder/"contexts.sqlite"),
        reference_inputs={k:reg[k] for k in ("original","source_fixture","source_table","query","rate_admission")},
        fixed_keys=42,source_scopes=14,native_direct_calls=len(seen),verified=len(seen),unresolved=0,not_admitted=42-len(seen),
        per_variant=per_variant,independent_sql=sql,model_arrivals=0,scope="New explicitly descriptive facts operation. The product, original authorized row and its witnesses were reopened. Original bounded decision and native action scores remain in their own historical denominator."))


if __name__=="__main__":
    print(verify())
