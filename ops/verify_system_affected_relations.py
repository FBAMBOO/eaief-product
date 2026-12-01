"""Recompute registered relation, source, timing and recovery outcomes directly from the 020 original raw observations."""
from pathlib import Path
from hashlib import sha256
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT,OUT,read,ref,checked,classify,save
from verify_system_observed import connection
def verify():
    base=OUT.parent/"release-020/affected-cases/run-001";group=base;reg,end=ref(base/"protocol.json"),ref(base/"end.json");p,e=read(checked(reg)),read(checked(end))
    assert e["registration"]==reg and e["candidate"]==p["candidate"]==read(OUT/"installed-reference-020.json")["candidate"]
    assert e["outcomes"]=={k:k not in ("AC01","AC09") for k in e["groups"]}
    cases=("catalog","epochs","time-boundary","temporal-replay","reordering","withdrawal","A03-negative","A03-versions");raw=[];starts=[];ends=[];windows=[reg,end]
    for f in cases:
        link=e["groups"][f];r=read(checked(link));assert r["candidate"]==p["candidate"] and r["registration"]==reg
        raw+=[link,*r["raw"]];windows.append(link);starts.append(r["started_at"]);ends.append(r["ended_at"])
    d=base/"temporal-replay";epoch=base/"epochs";r=read(d/"native.json")
    native={(s,v,o):h for s,v,o,h in r["durable_source_versions"]}
    assert set(native)=={(s,i,i) for s in ("sql","file") for i in (1,2)} and len(set(native.values()))==4
    for name,vals in (("sql",(11,13)),("file",(21,24))):
        x=r["cases"][name];first,last,pinned=x["before"],x["after"],x["frozen"]
        assert (first["value"],last["value"])==vals and (first["known"],last["known"])==(1,12)
        for i,v in enumerate((first,last),1):
            assert v["status"]=="fact" and v["valid_from"]==1 and v["valid_until"]==10 and v["version"]==i
            assert v["evidence"]["sha256"]==native[name,i,i]
        assert all(first[k]==pinned[k] for k in first if k!="snapshot") and x["edge"]["status"]=="unavailable"
        assert x["early"]["watermark"]==1 and x["replay"]["watermark"]==2 and x["unknown"]=="Unusable lifecycle or time interval"
    history=ref(epoch/"raw/checks.json");epochs=read(checked(history));v={x["case"]:x["actual"] for x in epochs}
    assert v["two explicitly open intervals"]==["conflict",2] and v["before-correction"]==v["pinned-view"] and v["at-correction"]!=v["pinned-view"]
    proof=ref(base/"reordering/raw/native.json");data=read(checked(proof));assert set(data)=={"sql","file"}
    for name,r in data.items():
        src=r["ordered_source_rows"];assert [(seq,rev) for seq,rev,h,b in src]==[(1,2),(2,1)]
        for sequence,rev,pin,body in src:
            assert sha256(json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()==pin
            assert body["source"]==name and body["version"]==rev
        assert r["reopened"]==r["current"] and r["before"]["watermark"]==1 and r["current"]["watermark"]==2
        first,second=(11,13) if name=="sql" else (21,24)
        assert [q.get("value") for q in r["queries"]]==[None,second,first,second,None]
        assert [q.get("version") for q in r["queries"]]==[None,2,1,2,None] and [q["status"] for q in r["queries"]]==["unavailable","fact","fact","fact","unavailable"]
        assert src[1][3]["known"]==1 and src[1][3]["known_until"]==src[0][3]["known"]==12
        assert len(src)==2 and r["unknown"]=="Unusable lifecycle or time interval"
    a=read(group/"time-boundary/native.json");t=read(group/"catalog/raw/native.json")["temporal"]
    assert a["as_of"]==[9,10,19,20] and [(w.get("version"),w.get("value")) for w in a["records"]]==[(1,7),(2,9),(2,9),(None,None)] and a["records"][-1]["status"]=="unavailable"
    for n,v in zip(a["as_of"][:3],a["records"]):assert v["valid_from"]<=n<v["valid_until"] and v["known"]<=a["known_at"]
    assert a["measurement_now"]-a["evidence_observed"]==301 and a["before"]["decision"]=="Ready" and a["after"]["results"][a["atom"]]["status"]=="stale" and a["after"]["decision"]=="Blocked" and a["receiver_calls"]==0
    assert (t["before"]["value"],t["overlap"]["status"],len(t["overlap"]["candidates"]),t["after"]["value"])==(7,"conflict",2,9)
    withdraw=base/"withdrawal";close=ref(withdraw/"end.json");w=read(checked(close));v=read(withdraw/"raw/observations.json")
    assert read(checked(w["registration"]))["candidate"]==p["candidate"];raw.extend([close,*w["raw"]])
    assert v["received_before"]==v["received_after"]==len(v["received_digests"])==1 and v["history_after"]==v["original_history"] and v["source_rows"]==[[False]]
    assert set(v["old_context"])=={"reopen","deliver"} and v["task_recalculation"]["status"]=="blocked"

    old=OUT.parent/"release-020/relations/run-001";alias=read(checked(p["original_relation_regression"]))
    assert alias["candidate"]==p["candidate"]
    raw.extend([p["original_relation_regression"],*alias["raw"]])
    sources=[];raw_ratio=read(base/"A03-negative/raw/raw.json"); extra=read(old/"aggregation/observations.json")
    legacy=[json.loads(i) for i in (old/"relations/checks.jsonl").read_bytes().splitlines()]
    assert len(legacy)==47 and all(x["actual"]==x["expected"] for x in legacy)
    observation={c["case"]:c["actual"] for c in legacy}
    for item in raw_ratio:
        vals=[]
        for i in item["inputs"]:
            with connection(checked(i["db"])) as db: rows=db.execute("select units,hours from source_rows order by rowid").fetchall()
            n=sum(a/b for a,b in rows)/len(rows) if i["source"]=="file" else sum(a for a,b in rows)/sum(b for a,b in rows)
            assert n==i["value"]==i["issued"]["value"]["value"] and i["issued"]["value"]["aggregation_sql"]==i["query"]
            vals.append(n);sources.append(i["db"])
        assert vals==([2,2] if item["panel"]=="equal-sample" else [4,5])
        assert item["relation"]["status"]=="conflict" and item["relation"]["value"] is None and item["relation"]["published"] is False
    expected={"coincident":("conflict","incompatible"),"different":("conflict","incompatible"),"corroboration":("candidate","matching"),"mixed":("conflict","unknown"),"legacy-single":("candidate","unknown"),"legacy-two":("conflict","unknown"),"explicit-blank":("conflict","unknown")}
    assert {x["case"]:(x["actual"]["status"],x["actual"]["aggregation_comparison"]) for x in extra}==expected
    for profile in ("none","partial","mature"):
        assert len(observation[profile+"/native and mirrored root"])==1 and observation[profile+"/homonymous independent identity"][0]=="conflict"
    o=read(base/"A03-versions/raw/version-pair.json/version-pair.json");a=read(base/"catalog/raw/native.json");b=read(base/"catalog/raw/checks.json")
    assert len(b)==12 and all(r["actual"]==r["expected"] for r in b)
    refs={r[0]+"/"+str(r[2]):r[4] for r in o["native_records"] if r[0]=="sql"}
    assert [(refs[k]["value"]["unit"],refs[k]["valid_from"],refs[k]["valid_until"]) for k in ("sql/1","sql/2")]==[("kg",0,10),("lb",10,40)]
    f=o["facts"]; assert set(o["historical"]["roots"])==set(o["former"]["roots"])=={f["left"],f["old"]}
    assert set(o["current_old_unit"]["roots"])=={f["left"]} and set(o["current_new_unit"]["roots"])=={f["new"]}
    assert [(r[0],r[2]) for r in o["knowledge_history"] if r[2]=="active"]==[(1,"active")]
    assert len(o["replay"])==2 and all(x["status"]=="denied" for x in o["replay"]) and a["temporal"]["overlap"]["status"]=="conflict"
    finding="Matched origins require explicit identity; the seven relation controls, three root-availability profiles, and historical mapping support the registered P/N conditions. Physical source version 1 was kg [0,10) and version 2 lb [10,40). Distinct unit queries each retain one appropriate root, historical queries retain both original roots, and old approval plus publish attempts failed. Only mapping v1 is active."
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]};nodes={}
    for num,detail,file in (("03",finding+" On this package each native formula remains visible and cannot be collapsed even at an equal fixture value.",ref(base/"A03-versions/raw/version-pair.json/version-pair.json")),("04","Open/closed source time, overlap, known-time and historical snapshot readback, the 300-second TTL boundary, withdrawn previously delivered evidence, blocked redispatch and immutable prior history all matched.",ref(base/"time-boundary/native.json"))):
        for k in ("W12-A"+num,"SIGN-AC"+num,*("SYS-T-AC"+num+"-"+x for x in "PNR")):classify(nodes,graph,k,"PASS",detail,file)
    classify(nodes,graph,"W12-F12","PASS","Two independently persisted data sources delivered revision 2 then revision 1. Both observed arrival watermarks, frozen views, effective intervals, unknown-time rejection, unbounded conflict and cold reopened queries match their independently hashed physical rows.",proof)
    raw+=sources;assert all(checked(x) for x in raw)
    return save("affected-relations-020",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["driver"],raw=raw,registered_at=p["registered_at"],started_at=min(starts),ended_at=max(ends),window_sources=windows,isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
