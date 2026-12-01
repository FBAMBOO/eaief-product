"""Calculate matched productivity and selection quality independently from both original model and CLI products."""
from collections import Counter
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,ref,read,checked,connection,save
from verify_system_reuse import digest

def verify(release="016-r2"):
    d=OUT.parent/("evaluation/numeric-advice-"+release);reg,end=ref(d/"protocol.json"),ref(d/"end.json")
    p,e=read(checked(reg)),read(checked(end));model=read(checked(p["model"]));assert e["protocol"]==reg
    original={};rows=[];score=Counter();seen=set()
    for source in model["rows"]:
        with connection(checked(source)) as db:
            for t,a,s,b,stop,blob,pin in db.execute("select * from cells"):
                if t not in ("T01","T-AC-01","T-AC-09"):continue
                assert digest(blob)==pin;record=json.loads(blob);choice=record["delivery"]["response"]["content"].strip()
                original[t,a,s]=pin,record["options"]["ABC".index(choice)]
    for raw in e["raw"]:
        x=read(checked(raw));key=x["task"],x["variant"],x["seed"];assert key not in seen and original[key]==(x["model_row"],x["proposed"]);seen.add(key)
        query=x["actual"]["query"];analysis=x["actual"]["analysis"];t=x["task"]
        assert x["protocol"]==reg and x["actual"]["state"]=="ok" and query["parameters"]["cutoff"]==20
        groups={m:{team:(n,h,r) for month,team,n,h,r in query["rows"] if month==m} for m in analysis["months"]};initial,current=(groups[m] for m in analysis["months"])
        assert set(initial)==set(current)=={"A","B"} and all(n/h==r for g in groups.values() for n,h,r in g.values())
        rates=[sum(x[0] for x in g.values())/sum(x[1] for x in g.values()) for g in groups.values()]
        weights=lambda g,k:g[k][1]/sum(x[1] for x in g.values())
        within=sum(weights(initial,k)*(current[k][2]-initial[k][2]) for k in initial)
        mix=sum(current[k][2]*(weights(current,k)-weights(initial,k)) for k in initial)
        assert rates==analysis["rates"]==[6,4] and within==analysis["within"]==-1 and mix==analysis["mix"]==-1 and analysis["causal"] is False
        facts=dict(before=rates[0],after=rates[1],within=within,mix=mix,relative=round(rates[1]/rates[0]-1,4),causal=False,ontology=False,matched=True,reconciled=within+mix==rates[1]-rates[0])
        assert x["facts"]==facts
        wrong=[k for k,v in p["fixed_meanings"][x["proposed"]].items() if facts[k]!=v];assert set(wrong)==set(x["mismatches"])
        score[t]+=not wrong
    assert seen==original.keys() and len(seen)==126 and score==e["counts"]
    nodes={}
    for task,key in [("T01","W12-B01"),("T-AC-01","W12-B07"),("T-AC-09","W12-B15")]:
        nodes[key]=dict(status="PARTIAL",criteria=dict(observed=f"42/42 model responses and CLI measurements. All physical team/month rows reproduce rates 6 and 4; both components -1; model proposal agreed with the measured facts in {score[task]}/42. Additional original business predicates remain separate."))
    return save("numeric-choices-"+release,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,counts=dict(score),eligible=126,
        run_binding=dict(candidate=p["candidate"],dataset=p["standard"],runner=p["runner"],raw=[*e["raw"],p["model"],*model["rows"]],registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(*sys.argv[1:]))
