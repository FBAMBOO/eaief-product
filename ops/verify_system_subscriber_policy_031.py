"""Recalculate source policy spans, durable denials and inbox contents, independent of the runner."""
from collections import Counter
from datetime import datetime
import json
from math import ceil
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import rfc8785
from verify_system_observed import connection
from verify_system_reuse import OUT, checked, digest, read, ref
from verify_system_root_causes_025 import immutable
from verify_system_subscription_withdrawal_031 import receipts

BASE = OUT.parent/"remediation-031"
PHASES = ["v1-granted","v2-withdrawn","v2-restored","v2-retry"]


def latency(events, markers, denied, patched):
    rows = events["events"]
    stamps = [r[2] for r in rows]
    assert sorted(stamps) == stamps and rows[0][0] == "call" and rows[-1][0] == "return"
    def find(label, after=-1, event="line"):
        return next(at for kind,line,at in rows if kind==event and line==markers[label] and at>after)
    reads = events["team_reads"]
    subject = find("subject")
    assert len(reads)==2 and stamps[0]<reads[0][0]<reads[0][1]<=reads[1][0]<reads[1][1]<subject
    lookup = find("lookup",subject)
    first_end = find("permission_denied",lookup,"exception") if denied else find("publisher",lookup)
    parts = dict(team_reads=sum(b-a for a,b in reads),subject_and_grant=first_end-subject)
    if denied:
        assert not any(line==markers["publisher"] for _,line,_ in rows)
        if patched:
            parts["audit_commit"] = find("audit_done",first_end)-find("audit",first_end)
    else:
        revalidation = find("revalidate",first_end)
        release = find("release_data",revalidation)
        window = find("window",release)
        window_end = next(at for e,l,at in rows if e=="line" and at>window and l in (markers["publisher"],markers["inbox_insert"]))
        parts.update(transactional_grants=release-revalidation,window_and_quota=window_end-window)
    assert all(v>=0 for v in parts.values())
    return parts


def check_build(source, amended):
    lock = "integrations/20261130/context-inspector/development-components.json"
    ws = "integrations/20261130/context-inspector/workspace.py"
    member = "adapters/engineering/__init__.py"
    parent = OUT.parent/"release-030/candidate/EAIEF-REF.zip"
    if not amended:
        assert source == parent
        return
    with ZipFile(parent) as before,ZipFile(source) as after:
        assert after.testzip() is None and set(before.namelist())==set(after.namelist())
        prior = json.loads(before.read("inventory.json"))
        new = json.loads(after.read("inventory.json"))
        changed = {n for n in prior if before.read(n)!=after.read(n)}
        assert changed=={member,lock,ws} and set(prior)==set(new)
        assert all(digest(after.read(k))==v for k,v in new.items())
        p,n = json.loads(before.read(lock)),json.loads(after.read(lock))
        entry = p["replacements"][member]
        assert entry["development_sha256"]==prior[member]
        entry["development_sha256"]=new[member]
        assert p==n
        expected_ws = before.read(ws).replace(digest(before.read(lock)).encode(),digest(after.read(lock)).encode())
        assert after.read(ws)==expected_ws
        assert digest(after.read("integrations/20261130/context-inspector/"+entry["reviewed_file"]))==entry["reviewed_sha256"]


def verify_one(label, amended):
    area = BASE/label
    [endpath] = [p for p in area.glob("attempt-*/end.json") if read(p)["code"]==0]
    end = read(endpath)
    folder = endpath.parent
    spec = read(checked(end["registration"]))
    assert spec["candidate"]==end["candidate"] and spec["phases"]==PHASES
    assert spec["registered_at"]<=end["started_at"]<=end["ended_at"]
    pins = [end["candidate"],spec["driver"],spec["delivery_driver"],spec["standard"],*end["raw"]]
    if amended:
        pins.extend([spec["base_protocol"],spec["build"]])
    for pin in pins:
        checked(pin)
    check_build(checked(end["candidate"]),amended)
    with ZipFile(checked(end["candidate"])) as z:
        source=z.read(spec["source"]["member"])
        assert digest(source)==spec["source"]["sha256"]
    markers=spec["source"]["markers"]
    text=source.decode().splitlines()
    for k,token in dict(subject="._session()",lookup="self.authority.as_uri()",publisher="as db,db:",revalidate="latest=db.execute",
                        permission_denied="No active report subscription",release_data="SELECT c.seq",window="when=self.clock()",
                        inbox_insert="INSERT INTO inbox.report_delivery").items():
        assert token in text[markers[k]-1]
    if amended:
        assert "scope=digest(" in text[markers["audit"]-1] and text[markers["audit_done"]-1].strip()=="raise"
    criteria = next(n["detail"]["criteria"] for n in read(checked(spec["standard"]))["nodes"] if n["id"]=="CHECK-P02")
    assert any(c["id"]=="P02.5" and "50ms" in c["criterion"] for c in criteria)
    keys=spec["subscriptions"]
    assert len(set(keys))==len(keys)==spec["latency_rule"]["samples_per_phase"]==100 and "control" not in keys
    assert spec["latency_rule"]["max_ns"]==50_000_000 and spec["latency_rule"]["adjustment_ns"]==0
    requests=[json.loads(r) for r in (folder/"requests.jsonl").read_bytes().splitlines()]
    traced=[json.loads(r) for r in (folder/"policy-events.jsonl").read_bytes().splitlines()]
    order=[(ph,key) for ph in PHASES for key in ["control",*keys]]
    assert len(requests)==len(traced)==len(order) and [(r["phase"],r["subscription"]) for r in requests]==order
    prior={}
    prior_audit=[]
    phases={}
    schema={}
    for i,ph in enumerate(PHASES):
        snap=folder/ph
        physical=receipts(snap/"batch.sqlite")|receipts(snap/"control.sqlite")
        with connection(snap/"policy.sqlite") as db:
            grants={k for (k,) in db.execute("SELECT subscription FROM report_subscription")}
            [(tenant,actor,team)]=list(db.execute("SELECT tenant,actor,team FROM team_access WHERE method='read'"))
            assert grants==({"control"} if i==1 else {"control",*keys})
        with connection(snap/"publisher.sqlite") as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            pub={(t,k,s):(r,img,h) for t,k,s,r,img,h in db.execute("SELECT * FROM sent_subscription")}
            assert set(pub)==set(physical) and all(pub[k]==(r,img,sha) for k,(r,v,img,sha,at) in physical.items())
            if amended:
                fields=[r[1] for r in db.execute("PRAGMA table_info(subscription_denial)")]
                assert fields==["seq","occurred_at","scope_sha256","reason"]
                journal=list(db.execute("SELECT seq,occurred_at,scope_sha256,reason FROM subscription_denial ORDER BY seq"))
            else:
                journal=[]
        for p in sorted(snap.glob("*.sqlite")):
            with connection(p) as con:
                names=[n for n, in con.execute("SELECT name FROM sqlite_schema WHERE type IN ('table','view','trigger') ORDER BY name")]
                if p.name in schema:
                    assert schema[p.name]==names
                schema[p.name]=names
        assert all(physical[k]==v for k,v in prior.items())
        wanted={(tenant,k,1) for k in ["control",*keys]}
        if i>=1: wanted.add((tenant,"control",2))
        if i>=2: wanted.update((tenant,k,2) for k in keys)
        assert set(physical)==wanted
        samples=[]
        components=[]
        full=[]
        expected_audit=[]
        for j,key in enumerate(["control",*keys]):
            r,tr=requests[101*i+j],traced[101*i+j]
            denied=key not in grants
            assert tr["watermark"]==r["watermark"]==ph[:2] and tr["subscription"]==r["subscription"]==key
            if denied:
                assert r["response"]=={"denied":"No active report subscription"} and (tenant,key,2) not in physical
                if amended:
                    scope=digest(rfc8785.dumps([tenant,actor,team,key]))
                    expected_audit.append((scope,datetime.fromisoformat(r["started"]).timestamp(),datetime.fromisoformat(r["finished"]).timestamp()))
            else:
                k=(tenant,key,int(ph[1]))
                assert r["response"]==dict(tenant=tenant,subscription=key,release_seq=k[2],image=pub[k][1],sha256=pub[k][2])
            parts=latency(tr,markers,denied,amended)
            total=sum(parts.values())
            assert 0<total<=r["elapsed_ns"]
            if key!="control":
                samples.append(total)
                components.append(parts)
                full.append(r["elapsed_ns"])
        assert journal[:len(prior_audit)]==prior_audit
        fresh=journal[len(prior_audit):]
        assert len(fresh)==len(expected_audit)
        if fresh:
            assert len(set(r[2] for r in fresh))==100
        for (seq,at,scope,reason),(expected,start,finish) in zip(fresh,expected_audit,strict=True):
            assert seq>0 and start<=at<=finish and scope==expected and reason=="No active report subscription"
        prior=physical
        prior_audit=journal
        def p95(values):
            return sorted(values)[ceil(.95*len(values))-1]
        phases[ph]=dict(batch_n=len(samples),native_denials_added=len(fresh),policy_including_audit_p95_ms=p95(samples)/1e6,
                        measured_policy_over_50ms=sum(t>50_000_000 for t in samples),policy_within_threshold=p95(samples)<=50_000_000,
                        full_request_p95_ms=p95(full)/1e6,component_p95_ms={k:p95([c[k] for c in components])/1e6 for k in components[0]})
    expected_tables={"batch.sqlite":["inbox_identity","report_delivery"],"control.sqlite":["inbox_identity","report_delivery"],
                     "policy.sqlite":["report_subscription","role_key","team_access"],
                     "publisher.sqlite":["active","build","changes","image","sent_subscription"]+(["subscription_denial"] if amended else [])}
    assert schema==expected_tables
    assert len(prior_audit)==(100 if amended else 0)
    return immutable(BASE/"review"/(label+".json"),dict(candidate=end["candidate"],registration=end["registration"],execution=ref(endpath),
        program=ref(Path(__file__).resolve()),phases=phases,tables=schema,native_denials=len(prior_audit),expected_denials=100,
        observed_native_denial_fraction=len(prior_audit)/100,physical_final=len(prior),full_scope=False,
        scope="Ordinary source team and report subscription policy only. Caller data did not supply any native audit record. The 100 declared IDs used one synthetic actor, team and recipient; one separately authorized recipient was the control."))


def verify():
    return {label:verify_one(label,fixed) for label,fixed in [("subscription-policy",False),("subscriber-audit-component",True)]}


if __name__=="__main__":
    print(verify() if len(sys.argv)==1 else verify_one("subscription-policy",False))
