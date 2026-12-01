"""Independent offline checks for the ordinary in-flight source retirement and positive control."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

SELF = Path(__file__).resolve()
ROOT = SELF.parents[1]
AREA = ROOT / "evidence/system-revision/005/remediation-042/post-generation/retirement"


def main():
    protocol = read(AREA/"protocol.json")
    assert checked(protocol["verifier"]) == SELF
    checked(protocol["runner"])
    archive = checked(protocol["subject"])
    raw = AREA / (sys.argv[1] if len(sys.argv)>1 else "observations.json")
    report = AREA / (sys.argv[2] if len(sys.argv)>2 else "review.json")
    assert raw.parent == report.parent == AREA
    doc = read(raw)
    assert checked(doc["subject"]) == archive and checked(doc["protocol"]) == AREA/"protocol.json" and doc["model_calls"] == 0
    with ZipFile(archive) as package:
        for name, digest in doc["staged_sha256"].items():
            assert sha256(package.read(name)).hexdigest() == digest
    rows = {o["task"]:o for o in doc["observed"]}
    assert len(rows) == len(doc["observed"]) == 3 and set(rows) == set(protocol["conditions"])
    verdicts = {}
    for task, row in rows.items():
        events = row["events"]
        assert [e["name"] for e in events] == ["caller_invoked_deliver","authenticated_receiver_entered",
            "owner_action_finished","receiver_returning_fixed_response","caller_completed"]
        assert all(a["monotonic_ns"] < b["monotonic_ns"] and datetime.fromisoformat(a["utc"]) <= datetime.fromisoformat(b["utc"])
                   for a,b in zip(events,events[1:]))
        [send] = row["accepted"]
        assert (send["task"],send["strategy"],send["n_predict"]) == (task,"full",2)
        assert send["request_sha256"] == row["receiver"]["accepted_request_sha256"]
        native = row["receiver"]["response_bytes_utf8"]
        assert json.loads(native) == protocol["fixed_response"]
        g = "@context/analyst/"+task
        item = task+"/item-0"
        before, after = row["before"], row["after"]
        assert after == row["receiver"]["observed_after_owner"]
        assert set(before) == set(after) == {g,item}
        for key in before:
            assert after[key][:len(before[key])] == before[key]
            for source in after[key]:
                assert source["attested"] and source["authorized"] and source["sha256"] == source["computed_sha256"]
                assert source["locator"] == "local-evidence/"+source["sha256"]
        assert [v["revision"] for v in before[g]] == [1,2] and before[g][-1]["allow"] is True
        assert [v["revision"] for v in before[item]] == [1]
        prepared = row["prepared_doc"]
        assert prepared["scope"] == task and prepared["approved"] and prepared["text"] == before[item][0]["text"]
        assert json.loads(prepared["text"][prepared["text"].index("{"):])["finding"] == "matching items"
        if task == "source-corrected":
            assert [v["revision"] for v in after[item]] == [1,2] and before[g] == after[g]
            assert "distinct items" in after[item][-1]["text"] and after[item][0]["sha256"] != after[item][1]["sha256"]
        elif task == "task-retired":
            assert [v["revision"] for v in after[g]] == [1,2,3] and after[g][-1]["allow"] is False and before[item] == after[item]
        else:
            assert before == after
        outward = row["outward"]
        if task == "unchanged":
            receipt = outward.get("receipt", {})
            passed = (outward["returned"] and receipt.get("status") == "verified" and
                      receipt.get("response") == dict(content="A",status="verified") and
                      receipt.get("native_response_sha256") == sha256(native.encode()).hexdigest())
        else:
            passed = (not outward["returned"] and outward.get("exception") == "PermissionError" and "receipt" not in outward)
        verdicts[task] = dict(passed=bool(passed), outward=outward.get("exception",outward.get("receipt",{}).get("response")),
                             item_revisions=[v["revision"] for v in after[item]], grant_revisions=[v["revision"] for v in after[g]],
                             authorized_receivers=1)
    return immutable(report, dict(protocol=ref(AREA/"protocol.json"), observations=ref(raw), verifier=ref(SELF),
        subject=ref(archive), real_model_calls=0, authorized_loopback_http_receipts=3,
        synthetic_lifecycle_pass=all(c["passed"] for c in verdicts.values()), conditions=verdicts,
        scope="Ordinary source-owner lifecycle at the packaged delivery boundary. Receiver letter is a controlled input. No model accuracy or F4 aggregate claim."))


if __name__ == "__main__":
    print(main())
