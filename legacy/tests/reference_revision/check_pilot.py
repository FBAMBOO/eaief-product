"""Compare the sealed, independently authored expectation to native observations in a separate process."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pilot import FIXTURE, GOLD_PIN, digest, save


def read(path):
    return json.loads(path.read_bytes())


def check(pilot, withdrawn, goldfile, out):
    gold = read(goldfile)
    protocol = read(pilot / "protocol.json")
    audit = read(pilot / "audit.json")
    assert digest(goldfile) == GOLD_PIN == protocol["independent_gold_sha256"]
    assert gold["fixture_sha256"] == protocol["fixture_sha256"] == digest(FIXTURE)
    assert gold["scope"] == protocol["id"] == audit["subject"]
    assert datetime.fromisoformat(gold["sealed_at"]) < datetime.fromisoformat(protocol["begins"])
    assert audit["source_before"] == audit["source_after"]
    for name, pin in audit["source_before"].items():
        assert digest(pilot / name) == pin
    observed = {row["label"]: row for row in audit["events"]}
    assert len(observed) == len(audit["events"]) == protocol["maximum_calls"]
    for name, row in observed.items():
        assert protocol["begins"] <= row["began"] <= row["ended"] <= protocol["ends"]
        assert digest(pilot / (name + ".json")) == row["response_sha256"]
    rows = {}
    for label in ["productivity", "restore"]:
        body = read(pilot / (label + ".json"))
        assert observed[label]["returned"] == 0 and body["state"] == "ok" and not body["analysis"]["causal"]
        result = body["query"]["rows"]
        assert len(result) == len(gold["groups"]) and len({tuple(row[:2]) for row in result}) == len(result)
        for row, expected in zip(sorted(result), sorted(gold["groups"])):
            assert row[:4] == expected[:4] and math.isclose(row[4], expected[4], abs_tol=1e-10, rel_tol=0)
        assert all(math.isclose(v, w, abs_tol=1e-10, rel_tol=0) for v, w in zip(body["analysis"]["rates"], gold["rates"]))
        assert body["metric_roots"] and body["plan_digest"] and body["query"]["watermark"]
        catalog = read(pilot / ("metric.json" if label == "productivity" else "restored-metric.json"))
        assert body["metric_profile"] == dict(catalog["profile"], watermark=catalog["watermark"])
        assert catalog["watermark"] == body["query"]["watermark"]
        rows[label] = body["query"]
    assert rows["productivity"] == rows["restore"]
    for label, gap in [("wrong-source", "metric-scope"), ("wrong-months", "metric-scope"), ("wrong-watermark", "metric-watermark")]:
        assert observed[label]["returned"] == 2 and read(pilot / (label + ".json")) == {"state": "blocked", "gap": gap}
    sample = read(pilot / "legacy-default.json")
    assert observed["legacy-default"]["returned"] == 0 and sample["state"] == "ok" and sample["query"]["rows"]
    selected = read(pilot / "selected-template.json")
    assert observed["selected-template"]["returned"] == 0 and selected["query"] == rows["productivity"]
    assert selected["metric_profile"] == read(pilot / "metric.json")["profile"]
    blocked = read(pilot / "empty-catalog.json")
    assert observed["empty-catalog"]["returned"] == 2 and blocked["state"] == "blocked"
    assert "analysis" not in blocked and len(blocked.get("rows", [])) == gold["empty_catalog_business_rows"]
    rules = read(pilot / "rules.json")["documents"]
    for date, answer in gold["rules"].items():
        body = read(pilot / (date + ".json"))
        assert observed[date]["returned"] == (0 if answer["current"] else 2)
        assert body["status"] == ("cited" if answer["current"] else "unresolved")
        for kind in ("current", "exceptions"):
            assert sorted(r["citation"]["key"] for r in body[kind]) == sorted(answer[kind])
            for claim in body[kind]:
                ref = claim["citation"]
                source = rules[ref["key"]]
                encoded = json.dumps(source, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                assert ref["revision"] == 1 and ref["sha256"] == sha256(encoded).hexdigest()
                assert claim["statement"] == source["statement"]
    cut = read(withdrawn)
    assert cut["original_pilot_protocol_sha256"] == digest(pilot / "protocol.json")
    assert cut["candidate_sha256"] == protocol["candidate_sha256"] and cut["source_sha256"] == digest(pilot / "source.sqlite")
    assert cut["metric_before"]["value"] == read(pilot / "productivity.json")["metric_profile"]
    assert cut["metric_before"]["roots"] and cut["metric_after"]["roots"] == [] and cut["next_request"]["state"] == "blocked"
    out.mkdir(exist_ok=False, parents=True)
    save(out / "readback.json", dict(scope=protocol["id"], observed_at=datetime.now(timezone.utc).isoformat(),
         reviewer="Codex /root/reftrial, producer verification against independent presealed expectations",
         candidate_sha256=protocol["candidate_sha256"], gold=GOLD_PIN, audit_sha256=digest(pilot / "audit.json"),
         withdrawal_sha256=digest(withdrawn), runner_sha256=digest(Path(__file__)), capabilities=["CAP-01","CAP-02"],
         source_watermark=rows["productivity"]["watermark"], monthly_groups=gold["groups"], period_rates=gold["rates"],
         observed_calls=len(observed), policy_dates=list(gold["rules"]), unapproved_deliveries_observed=0,
         confirmed="Eleven executed reference requests including wrong period, source and watermark, default and selected compatibility; native source withdrawal and backup restoration.",
         status="PASS_REFERENCE_TRIAL_SUBJECT_TO_INDEPENDENT_REVIEW", formal_acceptance=None))


if __name__ == "__main__":
    check(*[Path(arg).resolve() for arg in sys.argv[1:]])
