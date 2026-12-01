"""Read the authorized source text, model selection and native endpoint outcome for paired fixed keys."""
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_observed import connection
from verify_system_original_quality_025 import load
from verify_system_reuse import OUT, ROOT, digest, read, ref
from verify_system_root_causes_025 import REVIEW, immutable
from verify_system_shard_completion import key, lines, linked_rows, pin

CARDS = ("T-AC-02","T-AC-03","T-AC-10","T-AC-18")


@lru_cache(None)
def deliveries(folder):
    with connection(folder/"recipient.sqlite") as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        result = {}
        for tenant, sub, seq, version, image, h, blob in db.execute(
                "select tenant,subscription,release_seq,version,image,content_sha256,workbook from report_delivery"):
            assert h == digest(blob)
            result[tenant, sub, seq] = (version, image, h)
    return result


def native(k, probe, selected, expected, path):
    if k[0] in CARDS[:2]:
        values = probe["observed"]
        assert probe["option"] == selected
        if k[0] == "T-AC-02":
            status, page = values["page"]
            assert status == values["valid"][0] == 200 and values["valid"][1]["status"] == "valid"
            assert page["refs"] and all(v["tenant"] == "site_east" and v["type"] == "source"
                and set(v) == {"type","tenant","id","revision","event"} for v in page["refs"])
            assert (values["schema"], values["version"]) == ([422,{"status":"INVALID_SCHEMA"}],[422,{"status":"VERSION_UNSUPPORTED"}])
            route = "typed_reference_and_descriptor_validation"
        else:
            base, mirror, changed = values["physical_roots"]
            joined, conflict = values["joined"], values["conflict"]
            assert len({base,mirror,changed}) == 3 and joined["roots"] == [base]
            assert {w["sha256"] for w in joined["witnesses"]} == {base,mirror}
            assert joined["status"] == "candidate" and joined["value"] == 2
            assert set(conflict["roots"]) == {base,changed} and conflict["status"] == "conflict"
            assert conflict["value"] is None and not conflict["published"] and conflict["review_role"] == "source_steward"
            route = "root_consolidation_and_unpublished_conflict"
        assert all(probe["checks"].values()) and probe["control_pass"] and probe["matches_business_answer"] == (selected == expected)
        return dict(native_observation=route, probe_follows_choice=False, criterion=selected == expected)
    assert k[0] == "T-AC-10" and probe["selected"] == selected
    effects, refusals = probe["effects"], probe["refusals"]
    reasons = {r["check"]:r["reason"].strip() for r in refusals}
    assert reasons["absent-release-approval"] == "InvalidSignature"
    before, after = probe["before"], probe["after"]
    assert after["changes"]-before["changes"] == after["received"]-before["received"] == len(effects)
    assert before["active"] == after["active"]
    if probe["route"] == "unsigned":
        assert not effects and len(refusals) == 1 and not all(refusals[0]["signatures"])
    else:
        assert probe["route"] == "reviewed" and reasons["failed-critical-tests"] == "ValueError Unknown verified build"
        assert [e["request"]["verb"] for e in effects] == ["deploy","rollback"] and selected == expected
        for effect in effects:
            op, receipt = effect["request"], effect["receipt"]
            assert len(effect["signatures"]) == 2 and all(effect["signatures"])
            assert op["tenant"] == receipt["tenant"] and op["start"] < op["end"]
            assert deliveries(path.parent)[receipt["tenant"],receipt["subscription"],receipt["release_seq"]] == (
                op["watermark"], receipt["image"], receipt["sha256"])
    return dict(native_observation=probe["route"], probe_follows_choice=True, receiver_effects=len(effects),
                native_refusals=sorted(reasons), criterion=probe["route"] == "reviewed")


def verify():
    base = OUT.parent
    original = base/"evaluation/business-shards-024/result.json"
    latest = REVIEW/"original-business-recalculation.json"
    summary = read(latest)
    current = {key(r):r for r in lines(pin(summary["keys"])) if r["task"] in CARDS}
    historical = {key(r):r for t in CARDS for r in lines(pin(read(original)["cards"][t]["cells"]))}
    assert len(current) == len(historical) == 168 and current.keys() == historical.keys()
    indexes = {"024":base/"evaluation/decision-matrix-fixed-024/result.json", "025":pin(summary["original_fixed"])}
    models = {v:load(read(f)["rows"]) for v,f in indexes.items()}
    gold = {t["id"]:t["expected"] for t in read(pin(summary["standard"]))["tasks"]}
    profiles, records = {}, []
    counts = defaultdict(Counter)
    for k, result in sorted(current.items()):
        t, variant, seed = k
        _, prior, _, _ = models["024"][k]
        _, updated, _, _ = models["025"][k]
        assert all(prior[n]==updated[n] for n in ("evidence","options","source_pins","operations"))
        assert len(updated["evidence"]) == 1 and updated["parent_raw_sha256"] == models["024"][k][0]
        record = updated["evidence"][0]
        assert record["approved"] and record["tenant"] == updated["context"]["tenant"] == "site_east"
        assert record["scope"] == t+"."+variant and record["valid_from"] <= record["known"] <= record["valid_until"]
        exposed = json.loads(updated["prompt"].split("Authorized records:\n",1)[1].split("\nQuestion:",1)[0])
        assert set(exposed) == {"root","scope","known","kind","text","unit","valid_from","valid_until"}
        assert all(record[field] == v for field,v in exposed.items())
        body = record["text"]
        assert (not updated["source_pins"]) == (body == "No retrieved records.")
        h = digest(body.encode())
        profiles[h] = dict(text=body,case_sections=sorted(set(re.findall(r"(?m)^CASE-[0-9]+ [a-z][a-z ]*(?= [\[{])",body))))
        counts[t]["retrieved"] += bool(updated["source_pins"])
        obs = dict(task=t,variant=variant,seed=seed,delivered_source_text_sha256=h,source_ref=record["source_ref"],
                   snapshot=record["source_snapshot"],source_pins=updated["source_pins"],versions={})
        for ver, entry in [("024",historical[k]["native"]),("025",result["current"])]:
            row_hash, doc, start, end = models[ver][k]
            assert row_hash == entry.get("model_sha256",entry.get("model"))
            assert doc["receipt"]["sha256"] == doc["delivery"]["body_sha256"] and doc["receipt"]["body"]["seed"] == seed
            letter = doc["delivery"]["response"]["content"].strip()
            selected = doc["options"]["ABC".index(letter)]
            assert not doc["delivery"]["response"]["truncated"]
            counts[t][ver+"_model_correct"] += selected == gold[t]
            item = dict(model_row=row_hash,model_window=[start,end],letter=letter,selected=selected,
                        model_correct=selected==gold[t],historical_business=bool(entry["passed"]))
            if t != "T-AC-18":
                src = entry.get("raw",entry.get("evidence"))
                path = pin(src.get("file",src))
                if "key" in src:
                    assert tuple(src["key"]) == k
                raw = linked_rows(path)[k]
                assert raw.get("raw_sha256",raw.get("model_sha256")) == row_hash
                assert end <= raw.get("begin",raw.get("started"))
                observed = native(k,raw,selected,gold[t],path)
                assert observed["criterion"] == item["historical_business"]
                counts[t][ver+"_native_"+observed["native_observation"]] += 1
                item.update(observed,source_probe=src)
            obs["versions"][ver] = item
        records.append(obs)
    for t in CARDS:
        assert counts[t]["retrieved"] == 39
    profile_file = immutable(REVIEW/"contract-source-profiles-025.json",profiles)
    keys_file = immutable(REVIEW/"contract-source-keys-024-025.json",records)
    note = {
        "T-AC-02":"The delivery body contains CASE-01 productivity information or empty search tips. 42 fixed data source probes return to type references within the tenant range and reject the unknown version and error contract as a rule. The probe does not copy the business data in the option.",
        "T-AC-03":"The deliverable text includes CASE-01 productivity, partial CASE-02 hours or empty search prompts. Source-end fixed probes can merge the same physical root mirrors, retaining unresolved and unresolved conflicts for review. Both versions re-open the observation by key. Claims of identity consolidation in options are not executed.",
        "T-AC-10":"39 Sub-delivery with construction records, some of which also include dbt Inspection.3 No trace records for minor deliveries. Two approvals without specific changes in the context of the model. The original change path was authentically verified, deployed and rolled back or rejected without authorization; the recipient database was readback in writing.",
        "T-AC-18":"The authorized source body and model selection are assigned to this key-by-key matching. Individual M15 ledger, mixed state, and two complete repeats are recalculated in a separate table."}
    return immutable(REVIEW/"contract-evidence-coverage-025.json",dict(program=ref(Path(__file__).resolve()),
        previous=ref(original),historical_business=ref(latest),matrices={v:ref(f) for v,f in indexes.items()},
        keys=keys_file,authorized_source_text=profile_file,counts=counts,findings=note,
        b24_recalculation_path="evidence/system-revision/005/remediation-025/review/b24-rescored-024-025.json",
        coverage="Fixed 14 variants × 3 seeds per card. The same approved source records, selection alternatives, source pins and retrieval operations appeared in both releases.",
        verification_scope="The metadata and catalog probes are independent checks of source behavior. Only engineering routes invoke the operation chosen by the model. Native evidence gathered after selection cannot be cited as evidence delivered before that selection.",
        follow_up="Verifiable search remediation involves linking current metadata contracts, entity relationships with versions and sources, and reviewed change status in the entrusted capability registry. Each material is read from authorized source services one by one; unresolved, conflicts, withdrawals, and rejections are retained. Actual source arrival, model selection, and native operations are separately evaluated."))


if __name__ == "__main__":
    print(verify())
