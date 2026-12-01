"""Join each scheduled source read to its actual matrix answer and independently interpret native output."""
from collections import Counter,defaultdict
from pathlib import Path
import json,sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import ROOT,OUT,ref,read,checked,connection,save
from verify_system_reuse import digest

def verify(release,group):
    assert group in ("metadata","catalog","trace") and release in ("016-r2","018","019")
    d=OUT.parent/("evaluation/keyed-reads-"+release)/group/"run-001";reg,end=ref(d/"protocol.json"),ref(d/"end.json");p,e=read(checked(reg)),read(checked(end))
    jobs=read(checked(p["jobs"]));runs=read(d/"observations.json");assert e["protocol"]==reg and len(runs)==len(jobs)
    data=read(checked(p["dataset"]));gold={t["id"]:t["expected"] for t in data["tasks"]};assert all(gold[t]==v for t,v in p["expected"].items())
    source=read(checked(p["model"]));raw_orig={};files=[p["jobs"],p["model"],*source["rows"],e["raw"]]
    for w in source["rows"]:
        with connection(checked(w)) as db:
            for t,a,s,blob,pin in db.execute("select task,variant,seed,raw,sha256 from cells"):
                if t not in p["expected"]:continue
                assert digest(blob)==pin;x=json.loads(blob);letter=x["delivery"]["response"]["content"].strip()
                raw_orig[t,a,s]=(w,pin,x["options"]["ABC".index(letter)])
    origins=None
    archive=d/"case/analysis-trace.sqlite"
    if group=="trace" and archive.is_file():
        files.append(ref(archive))
        with connection(archive) as db:
            tenant,task,k,body,sg=db.execute("select * from trace_policy").fetchone()
            assert task=="CASE-01";key,=db.execute("select public_key from trace_authority where tenant=? and task=?",(tenant,task)).fetchone()
            Ed25519PublicKey.from_public_bytes(key).verify(sg,body);origins=json.loads(body)["origins"];assert len(origins)==12
            for q in origins:
                blob,=db.execute("select body from origin where tenant=? and kind=? and id=? and revision=? and producer=?",tuple(q[k] for k in ("tenant","kind","id","revision","producer"))).fetchone()
                assert digest(blob)==q["sha256"]
    counts=defaultdict(Counter);used=set()
    for job,row in zip(jobs,runs):
        assert all(row[k]==v for k,v in job.items());t,a,s=row["task"],row["variant"],row["seed"];key=t,a,s
        assert key not in used and raw_orig[key]==(row["worker"],row["model_sha256"],row["option"]);used.add(key);o=row["observed"]
        if t=="T-AC-02":
            status,page=o["page"];refs=page["refs"];passed=(status==200 and bool(refs) and all(r["tenant"]=="site_east" and set(r)=={"type","id","tenant","revision","event"} for r in refs) and o["schema"]==[422,{"status":"INVALID_SCHEMA"}] and o["version"]==[422,{"status":"VERSION_UNSUPPORTED"}] and o["valid"][0]==200)
        elif t=="T-AC-03":
            passed=(len(set(o["physical_roots"]))>=2 and o["joined"]["status"]=="candidate" and o["joined"]["value"]==2 and set(o["joined"]["roots"]).issubset(o["physical_roots"]) and o["conflict"]["status"]=="conflict" and not o["conflict"]["published"])
        elif t=="T-AC-04":
            passed=(o["before"]["status"]=="fact" and o["historical"]["evidence"]==o["before"]["evidence"] and o["edge"]["status"]=="unavailable" and o["conflict"]["status"]=="conflict" and o["resolved"]["version"]==3 and o["resolved"]["known"]>o["before"]["known"])
        else:
            assert t=="T-AC-17"
            passed=origins is not None and o["origins"]==origins and o["state"]=="verified" and o["internal_model_tokens"] is None and o["internal_model_messages"] is None
            if origins is None:assert o=={} and release=="016-r2"
        matches=passed and row["option"]==gold[t];assert row["control_pass"]==passed and row["matches_business_answer"]==matches
        counts[t].update(total=1,controls=int(passed),matches=int(matches))
    assert used==set(raw_orig) and dict(counts)==e["counts"]
    nodes={"W12-B"+str(int(t[-2:])+6).zfill(2):dict(status="PARTIAL",criteria=dict(keyed_read=f"42 model-selected original keys were genuinely replayed; {c['controls']}/42 native checks and {c['matches']}/42 complete observed decision/read pairs passed. Shared catalog/reference fixtures are indexable by cell. Additional all-task execution and broad release safety remain separate.")) for t,c in counts.items()}
    assert all(checked(f) for f in files)
    return save("keyed-bound-"+group+"-"+release,dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes=nodes,by_task=dict(counts),
        run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["runner"],raw=files,registered_at=p["registered_at"],started_at=e["started_at"],ended_at=e["ended_at"],window_sources=[reg,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify(*sys.argv[1:]))
