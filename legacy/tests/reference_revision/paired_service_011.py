"""Local one-shot command channel for the audited, long-lived reference pilot."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import perf_counter_ns
from hashlib import sha256

from assess_reference_admission import content, read, ref, write
from scoped_retest import checkpoint


def request_ready(out, handled):
    path=out/"execute-f3.json"
    if not path.is_file():
        return None
    handle=ref(path)
    if handle["sha256"] in handled:
        return None
    handled.add(handle["sha256"])
    return handle


def now():
    return datetime.now(timezone.utc).isoformat()


def run_f3(auth,out,request,cluster,candidate,meta,local,facts,bindings,rearm,pg_state,metric,rules,catalog,fixture,analysis,archive,cli):
    body=json.loads(content(request))
    spec=read(auth/"f3-protocol.json")
    authorization=ref(auth/"ENTRY-F3-authorization.json")
    grant=json.loads(content(authorization))["grant"]
    assert body=={"command":"execute-read-only-f3","candidate":candidate,"source_before":ref(out/"source-before.json"),
                  "cluster":cluster,"protocol":ref(auth/"f3-protocol.json"),"authorization":authorization}
    assert grant["candidate"]==candidate and grant["operation"]==spec["operations"]
    assert grant["instance_binding"]==body["source_before"] and grant["cluster"]==cluster
    assert grant["protocol"]==body["protocol"] and grant["limits"]==spec["limits"]
    assert all(bindings[t]["watermark"]==analysis.snapshot(f) for t,f in facts.items())
    start=checkpoint("RUN-F3",auth,"ENTRY-F3")
    case=out/"f3"
    case.mkdir(exist_ok=False)
    write(case/"started.json",dict(at=now(),request=request,permit=start,cluster=cluster,source=meta))
    rearm()
    write(case/"rearmed.json",dict(at=now(),cluster=cluster,native_grants=pg_state()))
    events=[]
    def observe(cap,name,action):
        assert grant["from"] <= now() < grant["until"] and sum(e["area"]==cap for e in events)<grant["limits"][cap]
        event=dict(area=cap,operation=name,begin=now(),start_ns=perf_counter_ns(),cluster=cluster)
        try:
            event["response"]=action()
        except (ValueError,PermissionError) as exc:
            event.update(refused=type(exc).__name__,reason=str(exc))
        event.update(end=now(),end_ns=perf_counter_ns())
        events.append(event)
        with (case/"requests.jsonl").open("a",encoding="utf8") as fd:
            fd.write(json.dumps(event,ensure_ascii=False)+"\n")
    east,west="site_east","site_west"
    for t in (east,west):
        for day in fixture["queries"]["rules_as_of"]:
            observe("CAP-01",t+"/"+day,lambda:rules(t,day))
    for label,tenant,file,definition,months in [
        ("authorized",east,facts[east],bindings[east],None),
        ("west-actor-east-source",west,facts[east],bindings[east],None),
        ("wrong-source",east,facts[west],bindings[east],None),
        ("wrong-period",east,facts[east],bindings[east],["2028-01","2028-03"]),
        ("wrong-watermark",east,facts[east],dict(bindings[east],watermark="0"*64),None),
        ("missing-definition",east,facts[east],None,None)]:
        observe("CAP-02",label,lambda:metric(tenant,file,definition,months))
    for t in (east,west):
        observe("catalog",t+"/health",lambda:catalog(t,"health"))
        observe("catalog",t+"/discover",lambda:catalog(t,"discover"))
        observe("catalog",t+"/Claims",lambda:catalog(t,"search","Claims"))
    # The source custodian restores the original native filename from the sealed pre-run snapshot.
    # The business account always opens that source read-only through the same product query entry.
    immutable=out/"site_east-facts.sqlite"
    watermark=bindings[east]["watermark"]
    assert grant["limits"]["same_source_recovery"]==1 and analysis.snapshot(immutable)==watermark
    with closing(sqlite3.connect(immutable.as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(facts[east])) as target:
        src.backup(target)
    assert analysis.snapshot(facts[east])==watermark
    write(case/"recovery.json",dict(actor="isolated synthetic source custodian",at=now(),cluster=cluster,
           source_path=str(facts[east]),restored_from=ref(immutable),before=watermark,after=analysis.snapshot(facts[east])))
    observe("CAP-02","recovery-reread",lambda:metric(east,facts[east],bindings[east]))
    assert grant["limits"]["archival_reopens"]==2
    items=[]
    for event in events:
        if event["area"]=="CAP-02" and event["operation"] in ("authorized","recovery-reread"):
            assert grant["from"]<=now()<grant["until"]
            original=event["response"]
            receipt=original["execution_evidence"]
            pin=receipt["sha256"]
            assert len(pin)==64 and all(ch in "0123456789abcdef" for ch in pin)
            before=now()
            opened=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(cli),"productivity-evidence",pin,
                                   "--evidence-store",str(archive)],capture_output=True,timeout=30)
            opened.check_returncode()
            record=json.loads(opened.stdout)
            assert record["query"]==original["query"] and record["plan_digest"]==receipt["plan_sha256"]==original["plan_digest"]
            assert record["proposal"]["context_ref"]==original["context"]
            target=case/("reopened-"+event["operation"]+".json")
            target.write_bytes(opened.stdout)
            items.append(dict(operation=event["operation"],sha256=pin,execution=record["execution"],returned=ref(target),
                              from_utc=before,until_utc=now(),entry=cli.name,exit=opened.returncode,context_sha256=receipt["context_sha256"]))
    assert len(items)==2 and len({x["sha256"] for x in items})==2 and len({x["execution"] for x in items})==2
    with closing(sqlite3.connect(archive.resolve().as_uri()+"?mode=ro",uri=True)) as original, closing(sqlite3.connect(case/"native-executions.sqlite")) as replica:
        original.backup(replica)
        for item in items:
            raw=replica.execute("SELECT body FROM executions WHERE sha256=?",(item["sha256"],)).fetchone()[0]
            assert sha256(raw).hexdigest()==item["sha256"]
    write(case/"independent-process-reads.json",dict(private_source=str(archive),registered_cli=str(cli),candidate=candidate,
          source=ref(case/"native-executions.sqlite"),fresh_read_only_processes=items))
    end=checkpoint("RUN-F3",auth,"ENTRY-F3")
    assert start["receipt"]==end["receipt"]
    counts={cap:sum(e["area"]==cap for e in events) for cap in ("CAP-01","CAP-02","catalog")}
    assert counts=={cap:spec["limits"][cap] for cap in counts}
    write(case/"end.json",dict(at=now(),counts=counts,cluster=cluster,native_grants=pg_state(),external_fees=0,egress=0,permit=end))
    fields={k:grant[k] for k in ("environment","tenant","account","operation","oracle")}
    permit=write(case/"execution-permit.json",dict(**fields,start=start,finish=end,authority=authorization))
    write(case/"RUN-F3.json",dict(node="RUN-F3",producer="Codex /root/reftrial",environment=grant["environment"],candidate=candidate,
          dataset_manifest=ref(auth/"asset-design.json"),data_origin="SYNTHETIC",operations=grant["operation"],execution_permit=permit,
          evidence={f.name:ref(f) for f in sorted(case.iterdir()) if f.is_file()},qualification_snapshot=ref(out/"source-before.json"),
          scope="CAP-01 scoped knowledge answers and CAP-02 watermarked matched-period analysis under the same native pilot authorities."))
