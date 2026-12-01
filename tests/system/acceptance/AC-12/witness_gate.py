"""Authorize the frozen AC-12 independent review nodes from their accepted parent and active SIM permit."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/"ops"))
from project_dispatch import DEST,check,frozen,sha
from f4_integrations import available

PARENT="W12-A12"
SCOPE="S-SCOPE-"+PARENT
NODES=["SYS-T-AC12-"+k for k in "PNR"]
TARGET="e7be4723d1612cd38600cc787b97db2f829e321ab1bd7b3402be801e0dd767b7"
BUILD=ROOT/"integrations/20261126/W12-T09/build-003/manifest.json"
PROTOCOL=ROOT/"integrations/20261126/W12-A12-readback/retest-protocol.json"
PROTOCOL_PIN="2ed79d91358d5d3c5193a2daaa206d62a799f655c4f80fee8bf868d98ad6ce16"


def original(ref):
    f=(DEST/ref["path"]).resolve()
    check(f.is_relative_to(DEST.resolve()),"Witness receipt outside dispatch archive")
    body=f.read_bytes()
    check(sha(body)==ref["sha256"],"Changed original "+ref["path"])
    return json.loads(body)


def check_witness(nodes):
    check(nodes and len(nodes)==len(set(nodes)) and all(k in NODES for k in nodes),"Unknown independent AC-12 review")
    api,graph,order,dag,_=frozen()
    ptr=json.loads((DEST/"current.json").read_bytes())
    reg=original(ptr["registry"])
    check(reg["binding"]==ptr["binding"] and reg["dag_sha256"]==dag,"Project or frozen DAG differs")
    now=datetime.now(timezone.utc)
    rec=reg["records"]
    states=api["evaluate"](graph,order,rec,reg["binding"],DEST,now)
    check(states[PARENT]["status"]=="ACCEPTED","The AC-12 product test has not been accepted")
    for k in nodes:
        n=graph[k]
        check(n["kind"]=="review" and n["deps"]==[PARENT] and n["detail"]["execution_card"]==PARENT and
              n["detail"]["id"]==k.removeprefix("SYS-") and states[k]["status"]=="READY","Witness is not READY: "+k)
    permit=rec[SCOPE]
    target=original(permit["evidence"]["subject"])
    auth=original(permit["evidence"]["authority"])
    obj,=auth["object_manifest"]
    check(states[SCOPE]["status"]=="ACCEPTED" and permit["status"]=="ACCEPTED" and
          permit["subject_sha256"]==permit["evidence"]["subject"]["sha256"]==auth["subject_sha256"]==TARGET and
          auth["decision"]=="APPROVED" and target["node_id"]==auth["node_id"]==SCOPE and auth["binding"]==target["binding"]==reg["binding"]
          and target["dag_sha256"]==dag and obj["version"]=="sha256:"+TARGET and
          api["timestamp"](obj["window_start"])<=now<api["timestamp"](obj["window_end"]) and
          api["timestamp"](permit["issued_at"])<=now<api["timestamp"](permit["expires_at"]),"Exact active AC-12 authorization is required")
    bound=target["integration_build"]
    check(available(ROOT,now).get(PARENT)==bound,"Registered AC-12 build or protocol changed")
    check((ROOT/bound["manifest"]["path"]).resolve()==BUILD and sha(BUILD.read_bytes())==bound["manifest"]["sha256"] and
          (ROOT/bound["retest_protocol"]["protocol"]["path"]).resolve()==PROTOCOL and
          sha(PROTOCOL.read_bytes())==bound["retest_protocol"]["protocol"]["sha256"]==PROTOCOL_PIN,
          "Only the reviewed read-only contract protocol on build-003 is allowed")
    for upstream,pin in target["product_subjects"].items():
        check(states[upstream]["status"]=="ACCEPTED" and rec[upstream]["subject_sha256"]==pin,"Changed qualified product "+upstream)
    parental=rec[PARENT]
    subject=original(parental["evidence"]["subject"])
    check(parental["upstream_receipts"][SCOPE]==states[SCOPE]["receipt_digest"] and parental["subject_sha256"]==parental["evidence"]["subject"]["sha256"] and
          subject["node_id"]==PARENT and subject["built_sha256"]==bound["manifest"]["sha256"] and
          subject["protocol_sha256"]==PROTOCOL_PIN and sorted(subject["original_cases"])==sorted(k.removeprefix("SYS-") for k in NODES),
          "Accepted parent does not bind these three original cases, build and protocol")
    return dict(nodes=nodes,checked_at=now.isoformat(),dag=dag,registry=ptr["registry"],binding=reg["binding"],target_sha256=TARGET,
                authority=permit["evidence"]["authority"],window=[obj["window_start"],obj["window_end"]],build=bound["manifest"],
                protocol=bound["retest_protocol"]["protocol"],parent=parental["evidence"]["subject"],
                upstream={k:states[k]["upstream_receipts"] for k in nodes})


def recheck(start):
    end=check_witness(start["nodes"])
    for key in end.keys()-{"checked_at","registry"}:check(start[key]==end[key],"Changed review jurisdiction: "+key)
    return end
