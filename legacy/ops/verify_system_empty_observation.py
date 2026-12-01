"""Recompute semantic-formula and empty-input observations using frozen native data, including failed controls."""
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import OUT,checked,connection,finish,read,ref

def formulas(p,records):
    raw=[]
    for a in records:
        outputs={}
        for i in a["inputs"]:
            kind=i["source"];sql=p["design"]["queries"][kind];pop=p["design"]["population"][a["panel"]]
            with connection(checked(i["db"])) as db:
                assert db.execute("select units,hours from source_rows order by rowid").fetchall()==list(map(tuple,pop))
            val=sum(n/h for n,h in pop)/len(pop) if kind=="file" else sum(n for n,h in pop)/sum(h for n,h in pop)
            native=i["issued"]["value"]
            assert sql==i["query"]==native["aggregation_sql"] and val==native["value"]==i["value"]
            assert i["origin_pin"]==i["audited_pin"] and i["origin_pin"] in a["relation"]["roots"]
            outputs[kind]=val;raw.append(i["db"])
        assert len(set(a["relation"]["roots"]))==2 and a["relation"]["published"] is False
        if a["panel"]=="equal-sample":
            assert outputs=={"file":2,"sql":2} and a["relation"]["status"]=="candidate" and a["relation"]["value"]==2
        else:
            assert a["panel"]=="unequal" and outputs=={"file":4,"sql":5} and a["relation"]["status"]=="conflict"
    assert len(records)==2
    return raw,"The two registered formulas independently give 4 and 5 in the first population and 2 and 2 in the second. The application retained both roots and published neither, but collapsed two non-equivalent formulas into one candidate when the sample values coincided."

def empty(records):
    assert records["valid_control"]["tool_invocations"]==1 and len(records["valid_control"]["rows"])==4
    statuses={}
    for row in records["experiments"]:
        assert (row["query_subprocesses_after"],row["query_subprocesses_before"],row["receiver_after"],row["receiver_before"])==(1,1,0,0)
        payload=json.dumps(row["submitted"]).encode()
        assert hashlib.sha256(payload).hexdigest()==row["source_ref_sha256"]
        ev=row["evaluation"]
        if row["submitted"]=={}:
            assert ev==row["attempt"]=={"kind":"error","type":"KeyError","reason":"'binding'"}
            statuses[row["name"]]="KeyError"
        else:
            statuses[row["name"]]=ev["value"]["decision"];assert ev["value"]["gaps"] or ev["value"]["reason"]
    assert statuses=={"literal-empty-object":"KeyError","empty-evidence-package":"Blocked","no-baseline-capability":"NotEvaluated","unknown-baseline-capability":"NotEvaluated"}
    return [],"A physical valid query returned four rows; all four negative requests caused zero new worker calls and zero receiver calls. The literal empty object raised KeyError(binding) in both evaluation and attempted use, failing the required explicit decision. The other three inputs returned Blocked or NotEvaluated with reasons; the missing-baseline cases also had empty structured gap lists."

def verify(number):
    assert number in ("03","05")
    suffix="/windows-observer" if number=="05" else ""
    d=OUT.parent/("evaluation/W12-A"+number+"-negative-016-r2"+suffix)
    reg,end=ref(d/"protocol.json"),ref(d/"execution.json")
    p,e,result=read(checked(reg)),read(checked(end)),read(d/"result.json")
    raw=result["raw"];records=read(checked(raw))
    assert result["protocol"]==reg and result["execution"]==end and e["code"]==0
    other,finding=empty(records) if number=="05" else formulas(p,records)
    data=p["original"] if number=="05" else reg
    if number=="05":assert read(checked(data))["candidate"]==p["candidate"]
    nodes=["SYS-T-AC"+number+"-N","W12-A"+number,"SIGN-AC"+number]
    return finish("original-negative-"+number+"-016-r2",__file__,reg,end,[(n,"FAIL",finding,raw) for n in nodes],data,[raw,*other],e["start"],e["end"],[reg,end],"Read-only isolated native product decision, synthetic inputs and captured source/worker readback.")
if __name__=="__main__":print(verify(sys.argv[1]))
