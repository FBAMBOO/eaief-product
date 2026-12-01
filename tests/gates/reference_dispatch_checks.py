"""Check revision routing, scope binding and refusal of incomplete receipts without changing the ledger."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
import reference_dispatch as dispatch


def refused(action):
    try:
        action()
    except (ValueError, KeyError):
        return
    raise AssertionError("A changed assessment was accepted")


def run():
    active, owner = dispatch.basis()
    current = dispatch.evaluate()
    nodes = {n["id"]:n for n in dispatch.decode((dispatch.REV / "dispatch/dag.json").read_bytes())["nodes"]}
    by_id = {row["node"]:row for f in sorted((dispatch.QUEUE / "decisions").glob("*.json"))
             for row in dispatch.decode(f.read_bytes())["rows"]}
    key = "W12-A10"
    row = by_id[key]
    node = nodes[key]
    reuse = dispatch.read(active["reuse"])["rows"]
    proof = dispatch.read(row["review"])["nodes"][key]
    validate = lambda: dispatch.evidence_record(row,key,current["baseline"],node,row["upstream"])
    check_scope = lambda: dispatch.verify_test_scope(key,row,node,nodes,reuse,{},proof)
    assert validate() == "ACCEPTED"
    check_scope()
    refused(lambda: dispatch.evidence_record(row,key,"outdated",node,row["upstream"]))
    refused(lambda: dispatch.evidence_record(row,key,current["baseline"],node,{}))
    real_read = dispatch.read
    subject = real_read(row["subject"])
    for change,check in (({"candidate":subject["dataset_manifest"]},check_scope),({"data_origin":"LICENSED_PUBLIC"},validate)):
        with patch.object(dispatch,"read",side_effect=lambda x: {**subject,**change} if x==row["subject"] else real_read(x)):
            refused(check)
    for change in ("self_review","missing_criterion","failed_criterion"):
        opinion = deepcopy(real_read(row["review"]))
        p = opinion["nodes"][key]["requirements"]
        if change == "self_review":
            opinion["reviewer"] = subject["producer"]
        elif change == "missing_criterion":
            p.clear()
        else:
            next(iter(p.values()))["status"] = "PARTIAL"
        with patch.object(dispatch,"read",side_effect=lambda x: opinion if x==row["review"] else real_read(x)):
            refused(validate)
    for key,n in nodes.items():
        if n["revision_policy"] == "site_release":
            assert current["nodes"][key]["state"] == "DEFERRED_SITE"
    registered = current["nodes"]["ENTRY-I-SOURCE"].get("grants",{})
    for node_key in ("S-SCOPE-W04-I02","S-SCOPE-W10-T03"):
        permits = current["nodes"][node_key].get("grants",{})
        for pin, permit in permits.items():
            if not permit.get("authority"):
                continue
            auth = dispatch.read(permit["authority"])["grant"]
            child = next(row for f in (dispatch.QUEUE/"decisions").glob("*.json")
                         for row in dispatch.decode(f.read_bytes())["rows"] if dispatch.fingerprint(row)==pin)
            family = next(dep for dep in child["upstream"] if dep.startswith("ENTRY-I-"))
            parent = current["nodes"][family]["grants"][child["upstream"][family]]
            assert dispatch.read(parent["subject"])["grant"]["candidate"] == auth["candidate"]
            assert dispatch.read(parent["subject"])["grant"]["oracle"] == auth["oracle"]
    if registered:
        assert len(registered) >= 2
        for pin,item in registered.items():
            reviewed_subject = dispatch.read(item["subject"])
            assert reviewed_subject["node"] == "ENTRY-I-SOURCE"
            assert not dispatch.scope_contains(reviewed_subject["grant"]["limits"],
                                               {"outside-the-registered-scope":1})
        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz or timezone.utc) + timedelta(days=50)
        with patch.object(dispatch, "datetime", Later):
            expired = dispatch.evaluate()
        assert expired["nodes"]["ENTRY-I-SOURCE"]["state"]=="INACTIVE_PERMISSION"
        assert expired["nodes"]["W12-A10"]["state"]=="ACCEPTED"
        assert expired["nodes"]["TRIAL-I-IDENTITY"]["state"]==current["nodes"]["TRIAL-I-IDENTITY"]["state"]
        for node_key in ("QUAL-I-SOURCE","QUAL-I-IDENTITY"):
            scopes = current["nodes"][node_key].get("assessed_scopes",{})
            if not scopes:
                continue
            trial = node_key.replace("QUAL-","TRIAL-",1)
            historical = expired["nodes"][node_key]
            assert not historical.get("receipt") and historical["state"]=="QUALIFICATION_OUTSIDE_WINDOW"
            assert historical["assessed_scopes"].keys()==scopes.keys()
            for pin,scope in scopes.items():
                after = historical["assessed_scopes"][pin]
                assert after["state"]=="QUALIFICATION_OUTSIDE_WINDOW" and after["subject"]==scope["subject"]
                assert after["review"]==scope["review"]
            assert {pin for pin,x in expired["nodes"][trial]["assessed_scopes"].items() if x["state"]=="ACCEPTED"} == {
                pin for pin,x in current["nodes"][trial]["assessed_scopes"].items() if x["state"]=="ACCEPTED"}
        for key in ("CHECK-P03","CHECK-P09","CHECK-P10"):
            check = by_id.get(key)
            if not check or current["nodes"][key]["state"] != "ACCEPTED":
                continue
            historical = expired["nodes"][key]
            assert historical["state"] == "ACCEPTED" and historical["receipt"] == dispatch.fingerprint(check)
            snapshot = dispatch.read(historical["historical_qualification_observation"]["ledger"])
            assert dispatch.witnessed_check(check, snapshot)
        if "CHECK-P09" in by_id:
            check = by_id["CHECK-P09"]
            historical = expired["nodes"]["CHECK-P09"]["historical_qualification_observation"]
            snapshot = dispatch.read(historical["ledger"])
            different = deepcopy(snapshot)
            different["nodes"]["QUAL-I-ACTION"]["receipt"] = "unrelated"
            assert not dispatch.witnessed_check(check, different)
            different = deepcopy(snapshot)
            different["nodes"]["CHECK-P09"]["review"] = check["subject"]
            assert not dispatch.witnessed_check(check, different)
            batch = {"baseline":current["baseline"],"rows":[{**check,"supersedes":dispatch.fingerprint(check)}]}
            with patch.object(dispatch, "datetime", Later):
                assert dispatch.evaluate(extra=batch)["nodes"]["CHECK-P09"]["state"] == "WAIT_DEPENDENCIES"
            assert not expired["nodes"]["QUAL-I-ACTION"].get("receipt")
            assert expired["nodes"]["F3-SLICE"]["state"] != "ACCEPTED"
            assert not expired["nodes"]["RUN-F3"].get("historical_qualification_observation")
            if "RUN-F3" in by_id:
                formal = by_id["RUN-F3"]
                grants = [r for f in sorted((dispatch.QUEUE/"decisions").glob("*.json"))
                          for r in dispatch.decode(f.read_bytes())["rows"] if r["node"] == "ENTRY-F3"]
                selected = next(r for r in grants if dispatch.fingerprint(r) == formal["upstream"]["ENTRY-F3"])
                original = dispatch.read(formal["review"])["nodes"]["RUN-F3"]
                dispatch.verify_test_scope("RUN-F3",formal,nodes["RUN-F3"],nodes,reuse,{"ENTRY-F3":{"row":selected}},original)
                assert dispatch.historical_check(formal,{},expired["nodes"],[]) is None
            qual = by_id["QUAL-I-ACTION"]
            with TemporaryDirectory(dir=ROOT/".runtime") as temporary, patch.object(dispatch,"QUEUE",Path(temporary)):
                dispatch.atomic(dispatch.QUEUE/"decisions"/"original.json",dispatch.encoded({"rows":[qual]}))
                observed = datetime.fromisoformat(historical["at"])
                class AtRegistration(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return observed.astimezone(tz or timezone.utc)
                with patch.object(dispatch,"datetime",AtRegistration):
                    dispatch.enroll_checks([check],snapshot)
                parents = dict(check["upstream"], **{"QUAL-I-ACTION":None})
                assert not dispatch.historical_check(check,parents,expired["nodes"],[{"rows":[qual]}])
                restored = dispatch.historical_check(check,parents,expired["nodes"],[{"rows":[check,qual]}])
                assert restored["receipt"] == dispatch.fingerprint(check)
                blocked = dict(expired["nodes"], **{"QUAL-I-ACTION":{"state":"REVIEW_CHANGED_DEPENDENCY"}})
                assert not dispatch.historical_check(check,parents,blocked,[{"rows":[check,qual]}])
                changed = dict(parents, **{"W09-T03":"different-active-card"})
                assert not dispatch.historical_check(check,changed,expired["nodes"],[{"rows":[check,qual]}])
                with patch.object(dispatch,"datetime",Later):
                    refused(lambda:dispatch.enroll_checks([check],snapshot))
        for tested in ("W04-I01","W04-I02","W08-T03","W09-T03","W10-T03"):
            if current["nodes"][tested].get("review"):
                assert expired["nodes"][tested]["state"]==current["nodes"][tested]["state"],tested
    until = "2026-12-01T00:00:00+00:00"
    for incomplete in ({},{"valid_until":until},{"window":{}},{"window":{"until":until},"valid_until":until},
                       {"valid_from":"2026-11-30","valid_until":until}):
        refused(lambda: dispatch.qualification_window(incomplete,{}))
    scoped = {"window":{"until":until}}
    with patch.object(dispatch,"read",return_value={"scope":scoped,"at":"2026-11-30T08:00:00+00:00"}):
        start, end = dispatch.qualification_window(scoped,{"original":{}})
        assert start < end and end.isoformat()==until
    with patch.object(dispatch,"read",return_value={"scope":scoped}):
        refused(lambda: dispatch.qualification_window(scoped,{"original":{}}))
    assert len(nodes)==588 and sum(current["card_counts"].values())==160
    assert "receipt" not in current["nodes"]["W06-T03"] or current["nodes"]["W06-T03"]["state"]=="ACCEPTED"
    assert dispatch.read(owner["prior_registry"])["records"]
    print("PASS active routing, scope binding, seven invalid assessments, 160 cards and site isolation")


if __name__ == "__main__":
    run()
