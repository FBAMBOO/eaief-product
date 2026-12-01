"""Independently measure a shared read-only source and identity run against its actual permits."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from assess_reference_admission import OUT, REV, ROOT, REVIEWER, content, read, ref, write


def verify(folder="006"):
    origin=OUT/"entry-intake-004"
    pilot=REV/("pilot-"+folder)
    joint=REV/("joint-trial-"+folder)
    before,after=read(joint/"before.json"),read(joint/"after.json")
    audit=read(pilot/"audit.json")
    withdrawal=REV/("withdraw-"+folder)/"readback.json"
    w=read(withdrawal)
    gold=REV/"f3-independent-seal-001/gold.json"
    metric=read(pilot/"productivity.json")
    totals=defaultdict(lambda:[0,0])
    with closing(sqlite3.connect((pilot/"source.sqlite").resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        intervals=db.execute("SELECT employee_id,team,valid_from,valid_until FROM employee_dim").fetchall()
        for ix,(table,column) in enumerate([("work_fact","units"),("time_fact","hours")]):
            for actor,day,mode,count in db.execute(f"SELECT employee_id,work_date,work_mode,{column} FROM {table}"):
                if day[:7] in ("2028-02","2028-03") and int(day[-2:])<=29 and mode=="production":
                    teams=[team for who,team,start,end in intervals if who==actor and start<=day<end]
                    assert len(teams)==1
                    totals[(day[:7],teams[0])][ix]+=count
    rows=[[m,t,u,h,u/h] for (m,t),(u,h) in sorted(totals.items())]
    assert rows==read(gold)["groups"]==metric["query"]["rows"]==read(pilot/"restore.json")["query"]["rows"]
    for name in ["protocol","audit","withdrawal","scored","before","central_ledger"]:
        content(after[name])
    assert audit["source_before"]==audit["source_after"] and audit["events"]==after["operations"][:-1] and len(audit["events"])==11
    for ev in audit["events"]:
        assert ev["response_sha256"]==ref(pilot/(ev["label"]+".json"))["sha256"]
    assert w["authority_before"][0][:-1]==w["authority_after"][0][:-1] and w["authority_before"][0][-1] is True and w["authority_after"][0][-1] is False
    assert w["source_changes"]==1 and w["next_request"]["state"]=="blocked" and w["source_opened_after_withdrawal"] is False
    refusal={n:read(pilot/(n+".json")) for n in ("wrong-source","wrong-watermark","wrong-months","empty-catalog")}
    assert all(x["state"]=="blocked" for x in refusal.values())
    destination=joint/"independent-qa.json"
    stamp=read(destination)["reviewed_at"] if destination.exists() else datetime.now(timezone.utc).isoformat()
    proof=write(destination,dict(reviewer=REVIEWER,reviewed_at=stamp,producer=after["producer"],candidate=before["candidate"],
         before=ref(joint/"before.json"),after=ref(joint/"after.json"),gold=ref(gold),source=ref(pilot/"source.sqlite"),
         raw_sink=ref(pilot/"productivity.json"),withdrawal=ref(withdrawal),original_audit=ref(pilot/"audit.json"),observations=11,
         observed_responses=11,charged=after["charged"],expected_actual_groups=rows,independent_reason_map=refusal,
         source_immutability=True,withdrawal_changed_rows=1,new_business_reads_after_withdrawal=0,
         limits="Two reference CAP01/02 identities, four explicit refusals, dated policy expiry, source withdrawal and subsequent denied read were observed. Other consumers, unavailable audit sink, cross-tenant reads and open-search recall were outside this permit."))
    for lane in ("IDENTITY","SOURCE"):
        entry,trial="ENTRY-I-"+lane,"TRIAL-I-"+lane
        grant=read(origin/(entry+"-authorization.json"))["grant"]
        assert before["candidate"]==grant["candidate"]
        assert before["nodes"][entry]["receipt"]==after["nodes"][entry]["receipt"]
        assert grant["from"]<=before["observed_at"]<=after["began"]<=after["ended"]<=after["observed_at"]<grant["until"]
        obs={k:grant[k] for k in ("environment","tenant","account","operation","oracle")}
        obs.update(source_before=ref(joint/"before.json"),source_after=ref(joint/"after.json"),shared_meter=after["charged"])
        for step,record in [("start",before),("finish",after)]:
            node=record["nodes"][entry]
            assert node["state"]=="ACCEPTED"
            obs[step]=dict(checked_at=record["observed_at"],node_id=trial,permit=entry,target_sha256=grant["candidate"]["sha256"],
                 central_ledger=record["central_ledger"],state=node["state"],receipt=node["receipt"])
        checked=write(joint/(trial+"-permit-readback.json"),obs)
        submitted=write(joint/(trial+".json"),dict(node=trial,producer=after["producer"],environment=grant["environment"],candidate=grant["candidate"],
             dataset_manifest=ref(ROOT/"tests/reference_revision/pilot-fixture.json"),data_origin="SYNTHETIC",operations=grant["operation"],
             execution_permit=checked,independent_recalculation=proof,original_audit=ref(pilot/"audit.json"),withdrawal=ref(withdrawal),
             scope="004 Specifies that the CAP01/02 source of certainty/watermark and restoration, read-only privileges and disables after withdrawal. Other supported paths are confirmed separately."))
        print(trial,submitted["sha256"],checked["sha256"])


if __name__=="__main__":
    verify()
