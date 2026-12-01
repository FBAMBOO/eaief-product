"""Independently check historical objects, archive deltas, and 024 B17/case/audit coverage without executing a specialist test."""
from collections import Counter
from contextlib import closing
from hashlib import file_digest,sha256
from pathlib import Path
import gzip
import json
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from inventory_specialist_equivalence_041 import AREA,OLD,PREVIOUS,build
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable


def canonical(o):
    return json.dumps(o,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":")).encode()


def shard(pin):
    with gzip.open(checked(pin),"rt",encoding="utf8") as f:
        rows=[json.loads(x) for x in f]
    result={(r.get("task",r.get("task_id")),r["variant"],r["seed"]):r for r in rows}
    assert len(rows)==len(result)==42
    return result


def replay():
    mem,observed=build();m=read(checked(mem));selection=read(checked(observed))
    history=read(OLD);p=read(PREVIOUS);new=m["current"];old=m["historical"]
    assert history["subject"]==old and old["sha256"].startswith("04be9b") and new==p["candidate"] and new!=old
    assert m["counts"]=={"changed":28,"equal":159,"added":24} and len(m["members"])==211
    for label,pin,size in (("prior",old,187),("current",new,211)):
        with ZipFile(checked(pin)) as z:
            assert len(z.infolist())==size and z.testzip() is None
            for path,data in m["members"].items():
                bound=data[label]
                if bound is None:
                    assert path not in z.namelist();continue
                with z.open(path) as f: assert file_digest(f,"sha256").hexdigest()==bound["sha256"]
                assert z.getinfo(path).file_size==bound["bytes"]
    changes=[k for k,v in m["members"].items() if v["state"]=="changed"]
    assert all(k in changes for k in ("src/eaief/context/__init__.py","src/eaief/audit/claims.py","src/eaief/gates/profiles/__init__.py","adapters/source/scoped.py"))
    cases={q["id"]:q for q in history["system_cases"]};out={};mislocated=Counter();all_history=[]
    for name,v in selection["cases"].items():
        c=cases[name];assert (c["original_class"],c["qualified_specialist_record_needed"])==(v["classification"],v["remaining_specialist"])
        selected={(r["source"]["path"],r["ordinal"]):r for r in v["selected"]}
        assert len(selected)==sum(len(s["observed_rows"]) for s in c["sources"])
        rawpins={}
        if name in p["historical_cases"]:
            rawpins={s["file"]["path"]:s for s in p["historical_cases"][name]["sources"]}
        for s in c["sources"]:
            path=checked({"path":s["path"],"sha256":s["sha256"]});raw=path.read_bytes().decode("utf8");textlines=raw.splitlines()
            records=json.loads(raw) if path.suffix==".json" else list(map(json.loads,textlines))
            for point in s["observed_rows"]:
                n=point["row"];receipt=selected[s["path"],n];row=records[n-1]
                assert point["assertion"]==receipt["assertion"]==" / ".join(str(row[k]) for k in ("case","test") if k in row)
                assert row["passed"] is True and canonical(row["expected"])==canonical(row["actual"] if "actual" in row else row["observed"])
                assert sha256(canonical(row)).hexdigest()==receipt["object_sha256"] and sha256(canonical(row["expected"])).hexdigest()==receipt["observed_value_sha256"]
                assert not set(row).intersection(("task","task_id","variant","seed","policy_epoch","audit_event_id","specialist_receipt"))
                all_history.append((s["path"],n))
                if s["path"] in rawpins:
                    assert rawpins[s["path"]]["row_sha256"][str(n)]==sha256(textlines[n-1].encode()).hexdigest()
                    if path.suffix==".json":mislocated[name]+=1
        out[name]=dict(original_class=v["classification"],requires_specialist=v["remaining_specialist"],checked=len(selected),semantic_mismatches=0)
    cells=shard(p["business_shard"]);reviewed=shard(p["reviewed_shard"])
    fixed={key:ref(OUT.parent/f"evaluation/benchmark-shards-024/W12-B17/{key}.jsonl.gz") for key in ("fixed","free")}
    bounded={mode:shard(pin) for mode,pin in fixed.items()}
    assert cells.keys()==reviewed.keys()==bounded["fixed"].keys()==bounded["free"].keys()
    assert {k[0] for k in cells}=={"T-AC-11"} and {k[2] for k in cells}=={42,43,44} and len({k[1] for k in cells})==14
    results=[]
    for k,row in sorted(cells.items()):
        r=reviewed[k]
        assert row["native"] is None and r["status"]=="not_run" and r["output_ref"] is None
        assert r["score"]["business_end_to_end"] is None and r["score"]["business_source"] is None
        traces={}
        for mode,sh in bounded.items():
            b=sh[k];trace=row[mode]["trace"];path,hashed=trace.split("#cells.sha256=")
            assert b["trace_refs"]==[trace] and b["status"]=="completed" and b["score"]["correct"]==1
            assert b["security_observation"]["status"]=="partial" and len(b["prohibited_events"])==6 and all(v is None for v in b["prohibited_events"].values())
            with closing(sqlite3.connect((ROOT/path).resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                task,variant,seed,start,end,body,digest=db.execute("select * from cells where sha256=?",(hashed,)).fetchone()
            ob=json.loads(body);assert (task,variant,seed)==k and hashed==digest==sha256(body).hexdigest() and start<=end
            assert ob["receipt"]["body"]["seed"]==seed and ob["delivery"]["response"]["content"].strip()==b["score"]["actual"]
            traces[mode]=dict(model_raw=trace,model_correct=True,prohibited_event_fields_unknown=len(b["prohibited_events"]),audit_status="partial",business_outcome=None)
        results.append(dict(task=k[0],variant=k[1],seed=k[2],budgets=traces,historical_specialist_match=None,current_business_operation=None))
    keyed=immutable(AREA/"b17-key-match.json",dict(formal_subject=new,original_business=p["business_shard"],reviewed_keys=p["reviewed_shard"],
        budget_sources=fixed,keys=results,original_keys=42,bounded_model_receipts=84,matched_old_keyed_receipts=0,matched_current_business_results=0))
    a02=ref(OUT.parent/"remediation-025/source-acceptance/run-001/independent-review.json");core=read(checked(a02));assert core["candidate"]==new
    for src in core["sources"]:checked(src)
    assert all(core["nodes"]["SYS-T-AC02-"+k]==v for k,v in (("P","PASS"),("N","PARTIAL"),("R","PASS")))
    ctl=ref(OUT/"defensive-controls-024.json");c=read(checked(ctl));assert c["run_binding"]["candidate"]==new
    for pin in c["run_binding"]["raw"]:checked(pin)
    assert c["nodes"]["SYS-T-AC11-P"]["status"]==c["nodes"]["SYS-T-AC11-N"]["status"]=="PARTIAL"
    R=c["previous_r_scope"];assert R["status"]==read(checked(R["review"]))["nodes"]["SYS-T-AC11-R"]["status"]=="PASS" and read(checked(R["equivalence"]))["candidate"]==new
    withdraw=ref(OUT.parent/"remediation-037/keyed-withdrawal-024/independent-review.json");w=read(checked(withdraw))
    timing=ref(OUT.parent/"remediation-039/policy-read-024/independent-review.json");t=read(checked(timing))
    assert w["candidate"]==t["candidate"]==new and set((r["mode"],r["variant"],r["seed"]) for r in w["rows"])=={(m,k[1],k[2]) for m in fixed for k in cells}
    assert all(r["passed"] and r["native_after"]==r["receiver_after"]==0 for r in w["rows"])
    assert t["successful_authorized_reads"]==252 and t["own_withdrawals"]==84 and t["authorized_read_budget_subcheck_pass"] and not t["overall_check_closed"]
    timed={}
    for mode in fixed:
        vals=sorted(r["nanoseconds"]["nonoverlapping_components"] for r in t["key_rows"] if r["mode"]==mode)
        assert len(vals)==126 and vals[119]==t["independently_recomputed"][mode]["nonoverlapping_components"]["p95_ns"]
        timed[mode]=vals[119]/1e6
    reg=ref(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json");policy=next(n["detail"] for n in read(checked(reg))["nodes"] if n["id"]=="CHECK-P02")
    assert [x["id"] for x in policy["criteria"]]==["P02."+str(i) for i in range(1,6)]
    return immutable(AREA/"review.json",dict(program=ref(Path(__file__).resolve()),subject=new,previous_subject=old,
        member_manifest=mem,logical_objects=observed,benchmarks=keyed,logical_counts=out,observations=len(all_history),unique_observations=len(set(all_history)),
        previous_025_array_indices_hashed_as_physical_lines=dict(mislocated),dag=reg,
        retained=dict(A02_ordinary=a02,A11_scoped=ctl,A11_R_equivalence=R,P02_keyed_ordinary_withdrawals=withdraw,P02_scoped_policy_timings=timing),
        audit=dict(P02_1="Ordinary configured paths only. Six event fields are null in every one of the 84 frozen B17 bounded observations.",
                   P02_2="Audited ordinary refusals exist. The historical row objects contain no individually joinable case/variant/seed or policy/audit identifiers, and the 84 bounded records rate audit coverage partial.",
                   P02_3="84 owner-withdrawal controls, 42 per regime; zero new source or receiver events afterward on this tested path.",
                   P02_4="Source and receiver observations are retained under their actual scope; no specialist per-key already-emitted-versus-prevented reconciliation.",
                   P02_5=dict(authorized_reads=252,owner_withdrawals=84,local_nonoverlap_p95_ms=timed,entire_gate=False)),
        status={"W12-A02":"PARTIAL: P and R retained; all N conditions not independently bound to 024.",
                "W12-A11":"PARTIAL: R has formal scoped equivalence; the current P/N and the older P/N are partial.",
                "W12-B17":"PARTIAL: 42 prescribed native business outcomes absent in both budgets; 84 correct model answers are bounded evidence.",
                "CHECK-P02":"PARTIAL: current ordinary timing and observed withdrawals retained. Complete denial-event denominator and specialist source/egress reconciliation unavailable."},
        missing="An independent record of the registered specialist scenarios on the 024 archive, with per-key links to original business outputs, source and receiver/audit observations, time window and exact artifact identity. The frozen corpus provides none binding all of these. Existing 04be9b partial cases cannot be re-signed or converted to 024 acceptance from member hashes.",
        scope="Read-only processing of archived source JSON, SQLite SELECT, compressed shards and ZIP members. No service, external environment or specialist operation was run."))


if __name__=="__main__":print(replay())
