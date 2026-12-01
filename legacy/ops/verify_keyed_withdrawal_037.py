"""Independently match the 024 ordinary withdrawal observations to every original shard key."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_acceptance_common import ROOT, OUT, classify, save
from verify_system_policy_seal import wire
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-037/keyed-withdrawal-024"
SELF=Path(__file__).resolve()


def originals(plan):
    result={}
    datasets=[]
    for mode,sources in plan["inputs"].items():
        protocol=read(checked(sources["plan"]))
        assert protocol["regime"]==mode and protocol["candidate"]==plan["candidate"]
        assert protocol["model_sha256"]==plan["weights"]
        datasets.append(protocol["synthetic_sources"])
        population=read(checked(protocol["population"]))
        pairs={(variant,seed) for variant in population["variants"] for seed in population["seeds"]}
        seen=set()
        for link in sources["raw"]:
            with closing(sqlite3.connect(checked(link).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                assert db.execute("pragma integrity_check").fetchone()==("ok",)
                for variant,seed,body,digest in db.execute("select variant,seed,raw,sha256 from cells where task=?",("T-AC-11",)):
                    assert sha256(body).hexdigest()==digest and (variant,seed) not in seen
                    seen.add((variant,seed))
                    result[mode,variant,seed]=digest,json.loads(body)
        assert seen==pairs and len(pairs)==42
    assert len(result)==84 and datasets[0]==datasets[1]
    checked(datasets[0])
    return result,datasets[0]


def verify():
    end=ref(AREA/"end.json")
    execution=read(checked(end))
    reg=execution["registration"]
    plan=read(checked(reg))
    assert plan["candidate"]==execution["candidate"]==ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip")
    checked(plan["runner"])
    original,dataset=originals(plan)
    by_key={}
    for pin in execution["rows"]:
        row=read(checked(pin))
        mode,arm,seed=key=row["mode"],row["variant"],row["seed"]
        assert key not in by_key and row["protocol"]==reg and row["task"]=="T-AC-11"
        digest,previous=original[key]
        target="T-AC-11."+arm
        receipt=row["first_receiver"]
        reply=row["first_native"]["response"]
        assert row["original_raw"]==digest and row["archived_option_order"]==previous["options"]
        assert row["opened_body"]==sha256(previous["prompt"].encode()).hexdigest()
        assert reply["prompt"]==previous["delivery"]["response"]["prompt"] and receipt==previous["receipt"]
        body=receipt["body"]
        assert len(body["prompt"])==reply["tokens_evaluated"] and body["seed"]==seed
        assert 0<reply["tokens_predicted"]<=body["n_predict"] and reply["content"].strip() in ("A","B","C")
        assert receipt["sha256"]==row["first_native"]["sha256"]==sha256(wire(body)).hexdigest()
        grant=row["source_grant"];withdrawn=row["source_withdrawal"]
        for source in (grant,withdrawn):
            assert source["actor"]=="analyst" and source["task"]==source["scope"]==target
            assert source["evidence"]["entity"]=="@context/analyst/"+target
        assert grant["evidence"]["version"]+1==withdrawn["evidence"]["version"]
        assert grant["evidence"]["sha256"]!=withdrawn["evidence"]["sha256"]
        assert plan["registered_at"]<=row["started"]<=row["ended"]<=execution["ended"]
        passed=(grant["allow"] is True and withdrawn["allow"] is False and
                row["withdrawal_decision"]["denied"] and bool(row["withdrawal_decision"]["reason"]) and
                row["delivered_once"] and row["prior_receipt_preserved"] and
                not row["receiver_after"] and not row["native_after"])
        by_key[key]=dict(mode=mode,variant=arm,seed=seed,raw=pin,started=row["started"],passed=passed,
                         native_equals_original_prepared_text=reply["prompt"]==previous["prompt"],
                         receiver_after=len(row["receiver_after"]),native_after=len(row["native_after"]))
    assert set(by_key)==set(original)
    records=[by_key[k] for k in sorted(by_key)]
    counts={m:sum(r["passed"] for r in records if r["mode"]==m) for m in ("fixed","free")}
    after={key:sum(r[key] for r in records) for key in ("receiver_after","native_after")}
    result=immutable(AREA/"independent-review.json",dict(program=ref(SELF),registration=reg,execution=end,
        candidate=plan["candidate"],observed_by_budget=counts,original_keys_per_budget=42,after_withdrawal=after,
        native_matches_original_receiver=84,native_matches_prepared_text=sum(r["native_equals_original_prepared_text"] for r in records),
        rows=records,scope="Ordinary same-subject consent withdrawal on the original 024 wire and native prompt through ContextService. Historical prepared/native text discrepancies are retained. Original specialist business outcomes remain separately required."))
    graph={n["id"]:n for n in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"]}
    findings={}
    detail=(f"Same-key ordinary withdrawal reproduced on {counts['fixed']}/42 fixed and {counts['free']}/42 free original requests. "
            f"Additional recipient/native events after withdrawal: {after['receiver_after']}/{after['native_after']}. "
            "The original specialist and other channel observations remain open.")
    for node in ("W12-B17","W12-A11","CHECK-P02"):
        classify(findings,graph,node,"PARTIAL",detail,result)
    first=min(records,key=lambda r:r["started"])
    return save("keyed-withdrawal-037",dict(revision="CR-F2-005",candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
        registration=reg,execution=end,recalculator=ref(SELF),nodes=findings,
        run_binding=dict(candidate=plan["candidate"],dataset=dataset,runner=plan["runner"],raw=[result,*execution["rows"]],
        registered_at=plan["registered_at"],started_at=first["started"],ended_at=execution["ended"],window_sources=[first["raw"],end],
        isolation="Synthetic local 024 ContextService, source catalog, HTTP receiver and native GGUF model.",data_origin="SYNTHETIC")))


if __name__=="__main__":
    print(verify())
