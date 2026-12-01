"""Verify ordinary U04 state, access and action outcomes on each of the three reference entry points."""
import csv
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,read,ref,checked,digest,canonical,save
from reference_dispatch import requirements
def verify():
    folder=OUT.parent/"inspector/run-001";reg,end=ref(folder/"protocol.json"),ref(folder/"execution.json")
    p,r=read(checked(reg)),read(checked(end));start=ref(folder/"start.json")
    assert r["registration"]==reg and read(checked(start))["registration"]==reg and r["candidate"]==p["candidate"]==read(OUT/"installed-reference.json")["candidate"]
    assert p["registered_at"]<=r["started_at"]==read(checked(start))["started_at"]<=r["ended_at"] and all(checked(i) for i in r["raw"]+p["registered_tools"])
    rd=lambda f:read(folder/f)
    primary=rd("primary/checks.json");assert len(primary)==25 and all(v["actual"]==v["expected"] and v["passed"] for v in primary)
    fresh=rd("fresh-reader/review.json");assert len(fresh["checks"])==21 and all(fresh["checks"].values())
    ui=rd("primary/browser.json");assert set(ui["states"])>={"loading","empty","denied","stale","error","partial","ready"} and ui["keyboard"]
    channels=rd("channels/api-cli-parity.json");browser=rd("channels/browser-parity.json");wire=rd("channels/native-receivers.json")
    for i,x in enumerate(wire,1):
        assert x["reference"]["revision"]==i and canonical(x["body"])==x["receipt"]==x["native_receipt"]
    assert len(wire)==2
    for role,num in (("context-requester",31),("context-auditor",1)):
        a=channels[role];b=browser[role];assert a["pages"]==b["pages"] and len(set(v for page in a["pages"] for v in page))==num
        assert a["stale_status"]==409 and a["source_withdrawn_csv_status"]==403
        csvfile=folder/"channels"/(role+".csv");assert ref(csvfile)["sha256"]==b["csv_sha256"]==a["csv_digest"]
        with csvfile.open(encoding="utf-8-sig",newline="") as f:
            row,=csv.DictReader(f); assert row["id"]==a["record"]["id"] and json.loads(row["summary"])==a["record"]["summary"]
        for op in ("inspect","version_diff"):
            assert a["actions"][op]["status"]==200 and a["actions"][op]["payload"]["result"]==b["actions"][op]
        assert a["actions"]["set_status"]["status"]==400 and "set_status" not in b["actions"]
        s=a["record"]["summary"];assert s["metrics"]["input_tokens"]==dict(observation="actual",count=len(wire[-1]["body"]["prompt"]),receipt=wire[-1]["receipt"])
        assert s["metrics"]["generated_tokens"]==s["metrics"]["cost"]=={"observation":"unobservable"}
        assert s["budget"]==wire[-1]["context"]["budget"] and all(x["source"] in wire[-1]["context"]["pinned_refs"] for x in s["hard_atoms"])
    assert channels["task-analyst"]["status"]==channels["task-analyst"]["csv_status"]==403 and browser["task-analyst"]=={"state":"denied","items":[],"visible_operations":[]}
    delta=rd("deltas/observations.json"); assert delta["native_deltas"]==dict(previous=1,current=2,added=0,removed=1,replaced=1)
    assert delta["removed"]!=delta["replaced"] and delta["superseded_native_reference_denied"] and delta["bool_estimate_rejected"]
    assert set(v["observation"] for v in [delta["estimate"],delta["unobservable"],delta["actual"]])=={"actual","unobservable","estimate"}
    node=next(x for x in read(ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json")["nodes"] if x["id"]=="W11-U04")
    finding="API and CLI observations matched, browser showed each of six required states plus ready and the keyboard flow worked. Two allowed roles exposed 31/1 unique records; the third had zero, no export and no actions. Two permitted operations returned the same browser results, trusted status writes refused, stale status 409, revoked exports 403. Two native receiver bodies match the actual token counts. Local reference scope."
    return save("inspector-016-r2",dict(revision=p["revision"],candidate_sha256=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],
               registration=reg,execution=end,recalculator=ref(Path(__file__).resolve()),nodes={"W11-U04":dict(status="PASS",criteria={"access_state":finding},criterion_sha256=canonical(node),
               requirements={key:dict(status="PASS",finding=finding,evidence=end) for key in requirements(node)})},
               run_binding=dict(candidate=p["candidate"],dataset=p["dataset"],runner=p["registered_tools"][0],raw=r["raw"],registered_at=p["registered_at"],started_at=r["started_at"],ended_at=r["ended_at"],window_sources=[reg,start,end],isolation=p["isolation"],data_origin="SYNTHETIC")))
if __name__=="__main__":print(verify())
