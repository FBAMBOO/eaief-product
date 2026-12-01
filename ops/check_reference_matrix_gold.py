"""Seal deterministic benchmark expectations and check previously archived native observations."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from itertools import product
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from assess_reference_admission import BASE, HOLDS, OLD, OUT, REVIEWER, REV, ROOT, fingerprint, read, ref, write

GROUP = OUT/"matrix-technical-gold-001"


def check(keys, registered):
    count=Counter(keys)
    return len(count)==len(registered) and set(count)==registered and all(n==1 for n in count.values())


def prepare():
    cards=read(BASE/"tasks/session_cards.json")["tasks"]
    shards={c["benchmark_shard"]["task_id"]:c for c in cards if c["id"].startswith("W12-B")}
    assert len(shards)==24
    arms=shards["T01"]["benchmark_shard"]["variants"]
    assert len(arms)==len(set(arms))==14
    assert all(c["benchmark_shard"]["variants"]==arms and c["benchmark_shard"]["seeds"]==[42,43,44] for c in shards.values())
    expected=sorted(product(sorted(shards),arms,[42,43,44]))
    assert len(expected)==1008
    inputs=read(OUT/"data-manifest.json")["archived_benchmark"]
    raw=ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"
    assert ref(raw)["sha256"]==inputs["sha256"]
    canon=read(raw)["tasks"]
    assert {r["id"] for r in canon}==set(shards)
    existing=GROUP/"gold.json"
    sealed=read(existing)["sealed_at"] if existing.exists() else datetime.now(timezone.utc).isoformat()
    source_scopes={c["id"]:dict(schema_class=c.get("risk"),expected_record_sha256=fingerprint(c["expected"]),
                                 authorized_for_scoring="Only fixed statements of certainty, verifiable.") for c in canon}
    return write(existing,dict(producer=REVIEWER,sealed_at=sealed,baseline=read(BASE/"manifest.json")["candidate_sha256"],
        method="Independently extrapolates from the revised taskcard and the signed original data member. This standard answer is generated without any model output from the database being read.",
        population=dict(tasks=24,variants=14,seeds=[42,43,44],total=1008,per_task=42,per_arm=72),
        expected_keys=expected,check_cases={"as_registered":True,"drop_one":False,"repeat_one":False,
                 "replace_with_duplicate_at_equal_count":False,"unknown_task":False},
        approved_deterministic_records=source_scopes,original_dataset_member=inputs,
        scope_by_node={"S-SCOPE-W12-T04":"1008 keys, fractional equations and the first three original receipt keys can be recalculated; independent business quality and cost recognition are different.",
                       "S-SCOPE-W12-F21":"Expected key, default key, repetition and original receipt exist; time series, item by item safety/quality criteria will still have to be independently observed.",
                       "S-SCOPE-W12-F22":"A fixed matrix of the unified budget, a comparison of the other group of budgets and the setting aside of separate numbers; the new blind test questions have not yet been released, and the formal business standard answers have not yet emerged."},
        limitations="Existing data are retrospective recalculations. This sealed storage can also be used for the forward-looking verification of new operations. Previously, blind or business threshold signatures must be certified in their originals."))


def observe():
    expectation=read(GROUP/"gold.json")
    registered={tuple(k) for k in expectation["expected_keys"]}
    source_reports=[]
    for label in ("matrix","matrix-concise"):
        folder=OLD/label
        dbfile=folder/"observations.sqlite"
        with closing(sqlite3.connect(dbfile.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            assert db.execute("PRAGMA quick_check").fetchone()==("ok",)
            output=db.execute("SELECT task,variant,seed,status,length(request),length(response),length(observation) FROM cells ORDER BY task,variant,seed").fetchall()
        keys=[tuple(r[:3]) for r in output]
        controls=dict(as_registered=check(keys,registered),drop_one=check(keys[1:],registered),
              repeat_one=check(keys+[keys[0]],registered),replace_with_duplicate_at_equal_count=check(keys[:-1]+[keys[0]],registered),
              unknown_task=check(keys[:-1]+[("UNKNOWN",keys[-1][1],keys[-1][2])],registered))
        assert controls==expectation["check_cases"]
        complete=sum(all(x and x>0 for x in row[4:]) for row in output)
        assert complete==1008
        prior=read(folder/"registration.json")
        assert prior["dataset"]==expectation["original_dataset_member"]["sha256"]
        source_reports.append(dict(profile=label,database=ref(dbfile),registration=ref(folder/"registration.json"),
              keys=len(keys),native_request_response_observation=complete,stored_status=dict(Counter(r[3] for r in output)),
              keys_hash=fingerprint(keys),per_task_support=dict(Counter(r[0] for r in output)),checks=controls,
              fixed_model=prior["model"],declared_local_limits=prior["budget"]))
    result=GROUP/"native-replay.json"
    stamp=read(result)["checked_at"] if result.exists() else datetime.now(timezone.utc).isoformat()
    return write(result,dict(producer=REVIEWER,checked_at=stamp,technical_gold=ref(GROUP/"gold.json"),
        source_reports=source_reports,matrix_rows_per_scope=1008,pooled_formal_count=None,
        references=[ref(OUT/"q06-readback.json"),ref(OUT/"Q06-CR004-BLIND-001/commitment.json")],
        conclusion="Two sets of technology matrices 1008 All primary requests, returns and observations are held; independent replacement with expected shortfall, weight, equivalence and unknown ID All rejected. Separate accounting, leaving unincorporated formal keys.",
        open=["Individual task-by-tape rating for this trial version","Quality, security and operational costs are applied simultaneously","Q06 Independent rating by two reviewers and signature by adjudication, business loss community and test date","Comparison of effective costs and behaviours of the Free Budget Group"]))


if __name__=="__main__":
    print(json.dumps(prepare() if sys.argv[1:]==["--seal"] else observe(),ensure_ascii=False))
