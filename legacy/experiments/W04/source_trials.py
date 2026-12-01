"""Run a single frozen W04 source card against its own fixture and independently read the source ledger."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import zipfile

from source_fixtures import build
from source_kinds import KINDS, commit_stream
from source_port import SourceLedger, SourcePort, Unavailable
from trial import PLAN_PIN, Recorder, ROOT


def digest(b):return hashlib.sha256(b).hexdigest()


def inspect_authority(path, query, args=()):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute(query,args).fetchall()


def execute(kind,tmp,r):
    raw,expected,counter=build(kind,tmp)
    ledger=SourceLedger(tmp/"source.db")
    live=lambda epoch: SourcePort(ledger.path,"a","reader",epoch,kind,lambda data:KINDS[kind](data,tmp))
    ledger.grant("a","reader",1,kind,True)
    ledger.event("a","target",1,raw)
    ledger.event("b","foreign",1,raw)
    ledger.event("a","restricted",1,raw,acl=["another"])
    ledger.event("a","no-acl",1,raw,acl=None)
    ledger.event("a","unversioned",None,raw)
    port=live(1)
    r.check("source_ledger_initial",[("target",1,"put")],inspect_authority(ledger.path,
            "SELECT key,revision,op FROM events WHERE tenant=? AND key=?",("a","target")))
    for op in ["describe","probe","capabilities","health"]:
        answer=port.call(op)
        r.check(op+"_identity",[kind,"a",1,"read_only"],[answer[k] for k in ("source","tenant","epoch","mode")])
    r.check("verify_acl",True,port.call("verify_acl","target"))
    r.check("fetch_native_expected",expected,port.call("fetch","target"))
    r.check("discover_allowed_only",["target"],port.call("discover"))
    r.check("snapshot_rows",{"target":expected},port.call("snapshot"))
    r.check("search_filters_before_ranking",{"target":expected},port.call("search"))
    r.check("search_empty",{},port.call("search",needle="UNMATCHED-A917"))
    r.check("first_change",[(1,"target","put")],[(e["seq"],e["key"],e["op"]) for e in port.call("change_feed")])
    r.check("empty_tombstones",[],port.call("tombstones"))
    for key in ("foreign","restricted","no-acl","unversioned"):
        r.rejection("deny_"+key,Unavailable,lambda k=key:port.call("fetch",k))
    r.rejection("no_implicit_write_or_revoke",Unavailable,lambda:port.call("revoke"))
    for name,delta,wanted in counter:
        ledger.event("a",name,1,dict(raw,**delta))
        if wanted is None:
            r.rejection("native_"+name,Unavailable,lambda n=name:port.call("fetch",n))
        else:r.check("native_"+name,wanted,port.call("fetch",name))
    if kind=="S01":
        with closing(sqlite3.connect(tmp/"warehouse.db")) as db, db:db.execute("ALTER TABLE sales ADD COLUMN drift")
        r.rejection("native_schema_drift",Unavailable,lambda:port.call("fetch","target"))
        with closing(sqlite3.connect(tmp/"warehouse.db")) as db, db:db.execute("ALTER TABLE sales DROP COLUMN drift")
    if kind=="S13":
        flags=("a","reader",1)
        def cutoff():raise ConnectionError("before durable checkpoint")
        r.rejection("stream_commit_interruption",ConnectionError,lambda:commit_stream(ledger.path,flags,raw,cutoff))
        first=commit_stream(ledger.path,flags,dict(raw,max_batch=1))
        r.check("stream_ack_after_restart",[0,{"k":"value"}],[first["committed_ack"],first["objects"]])
        second=commit_stream(ledger.path,flags,raw)
        r.check("stream_after_delete",[1,{},["i0","i1"]],[second["committed_ack"],second["objects"],second["consumed_ids"]])
        r.check("stream_repeat",second,commit_stream(ledger.path,flags,raw))
        r.check("stream_independent_durable_read",1,json.loads(inspect_authority(ledger.path,"SELECT state FROM subscriber")[0][0])["proposed_checkpoint"])
    ledger.event("a","target",2,{},op="delete")
    expected_tomb=inspect_authority(ledger.path,"SELECT seq,key,revision,op FROM events WHERE tenant='a' AND key='target' AND op='delete'")
    r.check("tombstone_independent_source",expected_tomb,[(v["seq"],v["key"],v["revision"],v["op"]) for v in port.call("tombstones")])
    r.rejection("fetch_deleted",Unavailable,lambda:port.call("fetch","target"))
    r.check("duplicate_cursor_no_new_changes",[],port.call("change_feed",after=expected_tomb[0][0]))
    ledger.grant("a","reader",2,kind,False)
    for op in ("describe","capabilities","probe","health","verify_acl","fetch","discover","search","snapshot","change_feed","tombstones"):
        r.rejection("revoked_"+op,Unavailable,lambda op=op:port.call(op,"target"))
    if kind=="S13":r.rejection("stream_no_stale_ack",Unavailable,lambda:commit_stream(ledger.path,("a","reader",1),raw))
    ledger.grant("a","reader",3,kind,True);restored=live(3)
    ledger.event("a","target",3,raw)
    for op in ("describe","capabilities","probe","health"):r.check("recovered_"+op,3,restored.call(op)["epoch"])
    r.check("recovered_fetch_and_search",expected,restored.call("fetch","target"))
    r.check("recovered_search",True,"target" in restored.call("search"))
    r.check("recovered_snapshot",expected,restored.call("snapshot")["target"])
    r.check("recovered_discovery",True,"target" in restored.call("discover"))
    r.check("recovered_acl",True,restored.call("verify_acl","target"))
    r.check("recovered_changes",[3],[v["revision"] for v in restored.call("change_feed",after=expected_tomb[0][0])])
    r.check("recovered_tombstone",[2],[v["revision"] for v in restored.call("tombstones")])
    ledger.event("a","barrier",2,raw)
    ledger.event("a","barrier",2,{},op="delete")
    ledger.event("a","barrier",2,raw)
    r.rejection("equal_revision_cannot_reopen_tombstone",Unavailable,lambda:restored.call("fetch","barrier"))
    r.check("equal_tombstone_change_only",["delete"],[v["op"] for v in restored.call("change_feed") if v["key"]=="barrier"])
    ledger.event("a","barrier",3,raw)
    ledger.event("a","barrier",3,raw,acl=["other"])
    ledger.event("a","barrier",3,raw)
    r.check("equal_revision_acl_cannot_widen",False,"barrier" in restored.call("search"))
    r.check("revoked_change_identifiers_hidden",False,any(v["key"]=="barrier" for v in restored.call("change_feed")))
    ledger.event("a","barrier",4,raw)
    ledger.event("a","barrier",4,dict(raw,conflicting_payload=True))
    r.rejection("equal_revision_conflict",Unavailable,lambda:restored.call("verify_acl","barrier"))
    ledger.event("a","barrier",None,raw)
    ledger.event("a","barrier",3,raw)
    ledger.event("a","barrier",5,raw)
    r.check("unknown_survives_late_and_new_unreconciled",False,"barrier" in restored.call("discover"))
    ledger.event("a","barrier",6,raw,op="reconcile")
    r.check("source_reconciliation",expected,restored.call("fetch","barrier"))
    for label, submitted in (("boolean",True),("false",False),("decimal-string","1"),("whole-float",1.0),
                             ("fraction",1.5),("zero",0),("negative",-1),("absent",None),("oversize",2**63)):
        key="typed-"+label
        cursor=inspect_authority(ledger.path,"SELECT MAX(seq) FROM events")[0][0]
        ledger.event("a",key,1,raw)
        ledger.event("a",key,submitted,raw)
        stored=inspect_authority(ledger.path,"SELECT typeof(revision),submitted_revision FROM events "
                                 "WHERE key=? ORDER BY seq DESC LIMIT 1",(key,))
        r.check(key+"/raw-rejection",[("null",json.dumps(submitted))],stored)
        r.rejection(key+"/invalidates-previous",Unavailable,lambda:restored.call("fetch",key))
        ledger.event("a",key,1,raw,op="reconcile")
        ledger.event("a",key,9,raw)
        ledger.event("a",key,8,raw,op="reconcile")
        r.rejection(key+"/unconfirmed-advance",Unavailable,lambda:restored.call("fetch",key))
        r.check(key+"/change-feed-hidden",False,any(e["key"]==key for e in restored.call("change_feed",after=cursor)))
        ledger.event("a",key,10,raw,op="reconcile")
        r.check(key+"/authority-reconcile",expected,restored.call("fetch",key))
    if kind=="S09":
        cmd=["git","-c","user.name=Fixture","-c","user.email=test@fixture.invalid","-c","commit.gpgsign=false","-C",str(tmp/"git")]
        subprocess.run(cmd+["commit","-qm","move test branch","--allow-empty"],check=True,capture_output=True)
        r.rejection("real_git_ref_moved",Unavailable,lambda:restored.call("fetch","target"))
    r.check("close","closed",restored.call("close"))
    r.rejection("closed_port",Unavailable,lambda:restored.call("health"))
    return dict(native_cases=[n for n,_,_ in counter],source_rows=inspect_authority(ledger.path,
                "SELECT seq,tenant,key,revision,op FROM events ORDER BY seq"),expected_native=expected)


def main(kind, plan, out):
    node="X-SCOPE-W04-"+kind
    if digest(plan.read_bytes())!=PLAN_PIN:raise ValueError("plan digest mismatch")
    with zipfile.ZipFile(plan) as z:
        cards=json.loads(z.read("EAIEF_development programme/dispatch/dag.json"))["nodes"]
    card=next(c for c in cards if c["id"]==node)
    out.mkdir(parents=True,exist_ok=False)
    def write(name,value):
        (out/name).write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding="utf8")
    write("criteria.json",dict(node=node,plan_sha256=PLAN_PIN,**card["detail"]))
    r=Recorder()
    with tempfile.TemporaryDirectory(prefix="eaief-w04-port-") as d:
        facts=execute(kind,Path(d),r)
    write("source-observations.json",facts)
    (out/"observations.jsonl").write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in r.rows),encoding="utf8")
    names=["source_trials.py","source_fixtures.py","source_kinds.py","source_port.py","trial.py"]
    files={f"experiments/W04/{name}":digest(Path(__file__).with_name(name).read_bytes()) for name in names}
    write("subject.json",dict(node=node,operation=card["detail"]["operation"],candidate_files=files,
                              backend="isolated tenant-scoped local source ledger plus source-specific synthetic native representation",
                              qualification=False,formal_acceptance=False))
    failures=[row["case"] for row in r.rows if not row["pass"]]
    write("manifest.json",dict(node=node,executor="Codex /root/baselines",checks=len(r.rows),failures=failures,
          independent_source="separate read-only SQLite connection; external staff review is separate",
          alternative="Full authorized discovery and snapshot reconciliation on the same seeded source.",
          rollback="Close the per-principal handle, discard isolated projection and reopen after source delegation.",
          license_cost="No supplier account or usage charges. Python stdlib; S09 additionally uses local Git without publication or distribution.",
          disposition="REWORK" if failures else "PRODUCER_OBSERVED_PENDING_INDEPENDENT_REVIEW",
          artifacts={name:digest((out/name).read_bytes()) for name in ["criteria.json","subject.json","source-observations.json","observations.jsonl"]}))
    print(node,len(r.rows),failures)
    return bool(failures)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind",choices=KINDS);p.add_argument("plan",type=Path);p.add_argument("out",type=Path)
    a=p.parse_args();raise SystemExit(main(a.kind,a.plan,a.out))
