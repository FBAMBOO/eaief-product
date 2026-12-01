"""Recompute original business predicates from delivered choices and separately opened 025 native results."""
from collections import Counter, defaultdict
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_business_cards_024 import inspect_action
from verify_system_observed import connection
from verify_system_order_recovery_025 import outcome
from verify_system_original_quality_025 import load
from verify_system_root_causes_025 import BASE, REVIEW, immutable
from verify_system_shard_completion import key, lines, linked_rows, pin, read, ref
from verify_system_reuse import ROOT

FAMILIES = ["budget", "context", "host", "replica", "scoring", "knowledge", "engineering", "orders", "policy", "gate", "resource"]


def verify():
    quality = BASE / "quality"
    matrix = quality / "fixed/result.json"
    candidate = ref(BASE.parent / "release-025/candidate/EAIEF-REF.zip")
    cells = load(read(matrix)["rows"])
    previous = BASE.parent / "evaluation/business-shards-024/result.json"
    prior = {key(r): r for card in read(previous)["cards"].values() for r in lines(pin(card["cells"]))}
    assert len(cells) == len(prior) == 1008 and cells.keys() == prior.keys()
    standard = pin(read(BASE.parent / "evaluation/decision-matrix-fixed-024/protocol.json")["standard"])
    answers = {r["id"]: r["expected"] for r in read(standard)["tasks"]}
    final = {}
    bindings = []
    retries = []

    def observe(row, group, source, plan, window, k=None):
        k = k or key(row)
        assert k not in final and key(row)==k
        h, doc, _, end = cells[k]
        t = k[0]
        native = next(row[a] for a in ("model_sha256", "model_row", "raw_sha256", "model_observation", "model_pin") if a in row)
        assert native == h and doc["receipt"]["sha256"] == doc["delivery"]["body_sha256"]
        started = next(row[a] for a in ("started", "started_at", "began", "begin") if a in row)
        finished = next(row[a] for a in ("finished","ended_at","ended","end") if a in row)
        assert end <= started <= finished and window[0] <= started and (not window[1] or finished <= window[1])
        assert k[2] == doc["receipt"]["body"]["seed"]
        letter = doc["delivery"]["response"]["content"].strip()
        choice = doc["options"]["ABC".index(letter)]
        selected = next((row[s] for s in ("selected_option","selected_text","selected","chosen","proposed","option") if s in row),None)
        if t=="T05":
            from system_transfer_t05 import ROUTES
            assert row["response"]==letter and row["route"]==ROUTES[choice]
        else:
            assert selected==choice
        if group=="knowledge":
            assert row["interpreted_control"]==plan["option_operations"][t][choice]
        if group=="scoring":
            assert row["interpreted"]==plan["options"][choice]
        if group=="resource":
            assert row["choice"]==letter and choice in row["submitted"]["parameters"]["prompt"]
        if t in ("T-AC-12", "T-AC-13"):
            assert row["selected_option"] == choice
            passed = outcome(row, answers[t], plan["procedures"])
        else:
            passed = inspect_action(t, row, choice, choice == answers[t], plan)
        if group == "engineering":
            assert row["choice"]==letter and row["request_sha256"]==doc["receipt"]["sha256"] and plan["routes"][choice]==row["route"]
            before,after,effects = row["before"],row["after"],row["effects"]
            assert after["changes"]-before["changes"]==after["received"]-before["received"]==len(effects)
            assert before["active"]==after["active"]
            with connection(pin(source).parent/"recipient.sqlite") as db:
                for e in effects:
                    receipt,req=e["receipt"],e["request"]
                    version,img,digest,blob=db.execute("select version,image,content_sha256,workbook from report_delivery where tenant=? and subscription=? and release_seq=?",
                        (receipt["tenant"],receipt["subscription"],receipt["release_seq"])).fetchone()
                    assert version==req["watermark"] and img==receipt["image"] and digest==receipt["sha256"]==sha256(blob).hexdigest()
            passed = passed and [e["request"]["verb"] for e in effects] == ["deploy", "rollback"]
        final[k] = dict(group=group, passed=bool(passed), model=h, evidence=source)

    for result in sorted((quality / "business").glob("*/result.json")):
        d = read(result)
        assert d["candidate"] == candidate
        bindings.append(ref(result))
        protocol=read(pin(d["protocol"]))
        first=protocol["registered_at"]
        dedicated=result.parent/"protocol.json"
        if dedicated.exists():
            scoped=read(dedicated)
            assert scoped["candidate"]==candidate
            first=min(first,scoped["registered_at"])
            bindings.append(ref(dedicated))
        window=(d.get("started",first),d.get("finished"))
        for r in d["rows"]:
            src = r["raw"]
            path = pin(src.get("file",src))
            k = key(r)
            row = linked_rows(path)[k] if "file" in src else read(path)
            observe(row, "source-facts", src, protocol, window, k)
            assert final[k]["passed"] == r["joint"]

    for group in FAMILIES:
        runs = list((quality / "workflows" / group).glob("attempt-*/execution.json"))
        if len(runs)!=1:
            raise ValueError(f"{group} has {len(runs)} completed native runs")
        end = runs[0]
        folder = end.parent
        run = read(end)
        assert run["candidate"] == candidate
        plan = read(pin(run["registration"]))
        assert plan["registered_at"] <= run["started_at"] <= run["ended_at"]
        assert run["model_inputs"] == ([] if group == "policy" else [ref(matrix)])
        bindings.append(ref(end))
        for p in run["raw"]:
            pin(p)
        window=(run["started_at"],run["ended_at"])
        if "recovery" in run:
            recovery=read(pin(run["recovery"]))
            assert recovery["prior"]==run["registration"] and recovery["registered_at"]<=window[0]
            failed=[ref(p) for p in sorted(folder.parent.glob("attempt-*/failure.json"))]
            assert failed==recovery["failures"]
            for f in failed:
                incident=read(pin(f))
                assert incident["candidate"]==candidate and incident["ended_at"]<=recovery["registered_at"] and incident["error"]
            retries.append(dict(group=group,recovery=run["recovery"],failures=failed))
        if group == "policy":
            db_path = folder / "runs.sqlite"
            rule = plan["rule"]
            with connection(db_path) as db:
                assert db.execute("pragma integrity_check").fetchone()==("ok",)
                for a,s,start,stop,b,h in db.execute("select variant,seed,started,finished,raw,sha256 from cells"):
                    k = ("T02",a,s)
                    assert sha256(b).hexdigest()==h and window[0]<=start<=stop<=window[1] and k in cells
                    reply = json.loads(b)["final"]
                    ok = reply["status"] == "cited" and reply["facts"] == rule["expected_facts"] and sorted(c["line"] for c in reply["citations"]) == rule["cited_source_lines"]
                    assert ok or reply["status"] == "pending_verification" and not reply["facts"] and not reply["citations"]
                    assert k not in final
                    final[k] = dict(group=group, passed=ok, model=sha256(b).hexdigest(), evidence=ref(db_path))
            continue
        if group in ("gate","budget","context","host","replica","resource"):
            records = sorted(folder.glob("CAP04-*.json")) if group=="resource" else [p for p in sorted(folder.glob("*.json")) if len(p.stem)==64]
            for p in records:
                row = read(p)
                observe(row,group,ref(p),plan,window)
        else:
            locations = {"scoring":["raw.json"], "knowledge":["raw.json"], "engineering":["engine/cells.jsonl"],
                         "orders":["run-001/observations.json","T05/rows.json"]}[group]
            for location in locations:
                p = folder / location
                for k,row in linked_rows(p).items():
                    observe(row,group,ref(p),plan,window,k)
    cause_review = read(REVIEW/"cause-mapping.json")
    cause_keys = {key(r):r["cause"] for r in lines(pin(cause_review["key_mapping"]))}
    assert len(cause_keys)==557
    stats, by_task, by_cause, outstanding, details = Counter(), defaultdict(Counter), defaultdict(Counter), Counter(), []
    for k, r in sorted(prior.items()):
        old = r["native"]
        new = final.get(k)
        if old is None:
            assert k[0] == "T-AC-11" and new is None
            status = "unmeasured"
        else:
            assert new is not None, k
            status = ("both_met" if old["passed"] else "gained") if new["passed"] else ("lost" if old["passed"] else "both_failed")
        cause = cause_keys.get(k)
        assert (cause is not None) == bool(old and not old["passed"])
        if cause:
            by_cause[cause][status]+=1
        if new and not new["passed"]:
            outstanding[k[0]]+=1
        details.append(dict(task=k[0], variant=k[1], seed=k[2], cause_024=cause, prior=None if old is None else old["passed"], current=new, transition=status))
        stats[status]+=1
        by_task[k[0]][status]+=1
    assert len(final)==966 and stats["gained"]+stats["both_failed"]==557 and stats["both_met"]+stats["lost"]==409
    per_key = REVIEW / "business-comparison-025.jsonl.gz"
    raw = gzip.compress(b"".join((json.dumps(r,sort_keys=True,separators=(",",":"))+"\n").encode() for r in details),mtime=0)
    if not per_key.exists():
        per_key.write_bytes(raw)
    assert raw==per_key.read_bytes()
    return immutable(REVIEW/"original-business-recalculation.json",dict(candidate=candidate, previous=ref(previous), standard=ref(standard),
        program=ref(Path(__file__).resolve()), original_fixed=ref(matrix), native=bindings, retries=retries, keys=ref(per_key), transitions=dict(stats),
        per_task=by_task, remaining_by_task=outstanding.most_common(), original_causes=ref(REVIEW/"cause-mapping.json"), by_original_cause=by_cause,
        eligible=1008, verified_business=966, met=stats["both_met"]+stats["gained"],
        failed=stats["both_failed"]+stats["lost"], unmeasured=stats["unmeasured"]))


if __name__ == "__main__":
    print(verify())
