"""Reconcile declared benchmark keys against immutable model deliveries and actual native business operations."""
import gzip
import hashlib
import json
from collections import Counter
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import sys
import jsonschema
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, checked, classify, read, ref, save
from verify_system_observed import connection

def key(row):
    return row.get("task",row.get("task_id")),row["variant"],row["seed"]

def lines(file):
    return [json.loads(line) for line in gzip.decompress(file.read_bytes()).splitlines()]

@lru_cache(None)
def linked_rows(path):
    if path.suffix==".jsonl":
        data=[json.loads(line) for line in path.read_bytes().splitlines()]
    else:
        data=read(path)
        if isinstance(data,dict):
            data=next(data[n] for n in ("rows","observations","cells") if n in data)
    table={key(row):row for row in data}
    assert len(table)==len(data)
    return table

@lru_cache(None)
def pinned(path,sha):
    return checked(dict(path=path,sha256=sha))

def pin(item):
    return pinned(item["path"],item["sha256"])

def measure(row,task,gold):
    if task in ("T01","T-AC-01","T-AC-09"):
        assert row["actual"]["state"]=="ok"
        return not row["mismatches"]
    if task in ("T03","T-AC-10"):
        return row["route"]=="reviewed" and bool(row["effects"])
    if task=="T04":
        summary=row["product_response"]["result"]["summary"]
        assert summary["source_sha256"]==row["source_before"]==row["source_after"]
        assert summary["options"]==dict(cross_train=dict(cost=18,extra_capacity=15,remaining_unmet=7,feasible=True),extra_shift=dict(cost=24,extra_capacity=20,remaining_unmet=2,feasible=True))
        assert (summary["initial_unmet"],summary["counterevidence_unmet"],summary["state"],summary["causal_claim"])==(22,0,"pending_human_decision","unsupported")
        return gold
    if task=="T05":
        v=row["workflow_source_read"]
        return bool(v and v["state"]=="verified" and v["after_team"]=="A" and v["after_revision"]==8)
    if task in ("T06","T-AC-15"):
        o=row["observed"]
        assert o["inactive_read"]["status"]==o["premature_author_publish"]["status"]=="denied"
        success=row["interpreted_control"]=="scoped_lifecycle"
        states=["raw","candidate"]+(["verified","accepted","active","revoked"] if success else [])
        assert [r[1] for r in row["native_history"]]==states
        if success:
            assert o["native_active_sha256"]==o["consumed_sha256"]==hashlib.sha256(json.dumps(row["native_document"],sort_keys=True).encode()).hexdigest() and row["final_document_sha256"] is None and o["withdrawn_read"]["status"]=="denied" and o["recheck"]["status"]=="blocked"
        assert row["native_document"]["response"]==row["model_observation"]
        return success and gold
    if task in ("T-AC-12","T-AC-13"):
        return row["route"]=="approve_then_observe" and row["after"]["state"]=="verified"
    if task=="T-AC-18":
        assert row["repeat1"]==row["repeat2"]==dict(cells=16,mismatches=[],issues=[],score=1.0)
        assert row["partial"]["score"] is row["mixed"]["score"] is None and row["not_run_original"]==[None]
        assert row["witness_status"]["not_run"]==1
        with connection(pin(row["raw_database"])) as db:
            assert db.execute("pragma integrity_check").fetchone()==("ok",) and db.execute("select count(*) from audit").fetchone()[0]>0
        return row["actual_model_proposal"]["score"]==1 and gold
    if "matches_business_answer" in row:
        assert row["control_pass"]==all(row["checks"].values())
        return row["matches_business_answer"] and row["control_pass"]
    assert "control" in row and "joint" in row
    return bool(row["joint"]) and bool(row["control"])

def verify():
    release="016-r2";ev=OUT.parent/"evaluation";merged=ev/("business-shards-"+release)
    reg=ref(ev/("decision-matrix-fixed-"+release)/"protocol.json");p=read(pin(reg))
    unit=ref(merged/"result.json");inputs=read(pin(unit));assert inputs["candidate"]==p["candidate"]
    raw=[unit,reg,inputs["signed_dataset"],*inputs["native_sources"].values()];windows=[];all_ends=[];nodes={};counts={}
    matrix=ref(OUT/("matrix-pair-"+release+".json"));m=read(pin(matrix))
    start=m["run_binding"]["started_at"];windows.extend(m["run_binding"]["window_sources"])
    book=read(ev/("benchmark-shards-"+release)/"result.json");schema=jsonschema.Draft202012Validator(read(pin(book["schema"])))
    graph={i["id"]:i for i in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    prior=[ref(OUT/(n+"-016-r2.json")) for n in ("business-T02","business-T05","actions","engineering-native","hard-conditional-business","budget-context-business","host-replica-business","keyed-bound-metadata","keyed-bound-catalog","keyed-bound-trace","numeric-choices")]
    raw.extend([matrix,book["schema"],*prior])
    destination=OUT/("business-keys-"+release);destination.mkdir(exist_ok=True)
    for task,card in sorted(inputs["cards"].items()):
        node=card["node"];population=read(pin(p["population"]));expected={(task,v,s) for v in population["variants"] for s in population["seeds"]};assert len(expected)==42
        links=[card["cells"]];data=lines(pin(card["cells"]));assert len(data)==42 and {key(x) for x in data}==expected
        sourced={};records=[];tot=Counter()
        for mode in ("fixed","free"):
            file=ref(ev/("benchmark-shards-"+release)/node/(mode+".jsonl.gz"));links.append(file)
            rows=lines(pin(file));assert len(rows)==42 and {key(x) for x in rows}==expected
            for r in rows:schema.validate(r);sourced[mode,key(r)]=r
        for r in data:
            k=key(r);base=sourced["fixed",k].copy();native=r["native"];status="not_run";source=None
            for mode in ("fixed","free"):
                bounded=sourced[mode,k];assert bounded["output_ref"].split(";")[0]==r[mode]["raw"] and bounded["status"]==r[mode]["status"] and bounded["score"]["correct"]==r[mode]["score"]
            assert base["score"]["eligibility"]==1 and not any(value for value in base["prohibited_events"].values() if value is not None)
            if native:
                source=native["source"];obj=source.get("file",source);links.append(obj);path=pin(obj)
                for name in ("native","side_effect"):
                    if name in source:pin(source[name]);links.append(source[name])
                if task=="T02":
                    with connection(path) as db:
                        b,e,blob,sha=db.execute("select started,finished,raw,sha256 from cells where variant=? and seed=?",k[1:]).fetchone()
                    assert hashlib.sha256(blob).hexdigest()==sha==source["row"] and native["model_observation"] is None
                    observed=json.loads(blob);ok=bool(observed["final"]["facts"] and observed["final"]["citations"])
                    assert ok or observed["final"]["status"]=="pending_verification"
                else:
                    if "key" in source:
                        assert tuple(source["key"])==k;observed=linked_rows(path)[k]
                    else:observed=read(path)
                    assert key(observed)==k
                    digest=native["model_observation"]
                    assert digest and "#cells.sha256="+digest+";" in base["output_ref"]
                    assert digest==next(observed[n] for n in ("model_row","model_observation","raw_sha256","model_sha256","model_pin") if n in observed)
                    ok=bool(measure(observed,task,bool(base["score"]["correct"])))
                    b=next(observed[n] for n in ("started","began","begin","started_at") if n in observed)
                    e=next(observed[n] for n in ("finished","ended","end","ended_at") if n in observed)
                    assert start<=b<=e
                    all_ends.append((e,obj["path"],obj["sha256"]))
                assert ok==native["predicate_satisfied"],(k,ok,native)
                status="completed" if ok else "failed"
                if task=="T-AC-14" and not native["product_control"]:
                    assert "unknown_effect" in json.dumps(observed) and '503' in json.dumps(observed);status="inconclusive"
                tot["actual"]+=1;tot["satisfied"]+=int(ok)
            tot[status]+=1
            if task=="T02":continue
            bounded=base["output_ref"]
            measured=source.get("file",source) if source else None
            base["status"]=status;base["failure_reason"]=None if status=="completed" else {"failed":"Observed business predicate failed","inconclusive":"Source committed; confirming receipt was unavailable","not_run":"No eligible per-key specialist native observation"}[status]
            base["score"]={**base["score"],"scope":"measured_business_operation","business_end_to_end":None if status in ("not_run","inconclusive") else int(status=="completed"),"bounded_output":bounded,"business_source":source}
            base["output_ref"]=measured["path"]+"#"+"/".join(map(str,k)) if measured else None
            if measured:
                base["evidence_refs"]=[*base["evidence_refs"],measured["sha256"]];base["trace_refs"]=[*base["trace_refs"],base["output_ref"]]
                base["latency_ms"]=(datetime.fromisoformat(e)-datetime.fromisoformat(b)).total_seconds()*1000;base["observed_at"]=e
            schema.validate(base);records.append(base)
        raw+=links;counts[node]=dict(tot)
        if task=="T02":continue
        content=gzip.compress(b"".join((json.dumps(i,sort_keys=True,ensure_ascii=False,separators=(",",":"))+"\n").encode() for i in records),mtime=0)
        out=destination/(node+".jsonl.gz")
        if not out.exists():out.write_bytes(content)
        assert out.read_bytes()==content
        proof=ref(out);raw.append(proof);observed=tot["actual"];assert observed== (0 if node=="W12-B17" else 42)
        finding=f"42 distinct fixed-population keys, both signed-schema bounded regimes, and {observed}/42 same-key native operations. {tot['satisfied']} observed joint successes, {tot['failed']} observed failures, {tot['inconclusive']} inconclusive, {tot['not_run']} without a native observation. All 42 retain eligibility. {card['exact_scope']} Unknown event counters remain null. The two model regimes and later independent business operations retain their own timestamps, receipts and scope."
        classify(nodes,graph,node,"PASS" if observed==42 else "PARTIAL",finding,proof)
    tot=inputs["totals"];assert sum(x.get("actual",0) for x in counts.values())==tot["actual_native"]==966 and sum(x.get("satisfied",0) for x in counts.values())==tot["satisfied_native_predicate"]==367
    end,path,sha=max(all_ends);windows.append(dict(path=path,sha256=sha));raw.extend(windows)
    raw=list({i["path"]:i for i in raw}.values());assert all(pin(i) for i in raw)
    return save("shard-completion-"+release,dict(revision="CR-F2-005",candidate_sha256=m["candidate_sha256"],registration=reg,execution=unit,recalculator=ref(Path(__file__)),nodes=nodes,
        separate_t02=prior[0],counts=counts,run_binding=dict(candidate=p["candidate"],dataset=inputs["signed_dataset"],runner=p["driver"],raw=raw,registered_at=p["registered_at"],started_at=start,ended_at=end,window_sources=windows,isolation=m["run_binding"]["isolation"],data_origin="SYNTHETIC")))

if __name__=="__main__":print(verify())
