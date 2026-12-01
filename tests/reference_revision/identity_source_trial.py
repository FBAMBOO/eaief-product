"""Exercise two ordinary reference tenants, source lifecycle uncertainty and an independent tool receiver."""
from contextlib import closing, ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
RUN=ROOT/"evidence/reference-revision/20261130"
FIXTURE=Path(__file__).with_name("identity-source-scenarios.json")


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path,v):
    with path.open("x",encoding="utf8") as f:
        json.dump(v,f,indent=2,ensure_ascii=False);f.write("\n")


def ref(path):
    return dict(path=path.relative_to(ROOT).as_posix(),sha256=sha256(path.read_bytes()).hexdigest())


def execute(home,out,registered):
    sys.path[:0]=[str(home),str(home/"src"),str(home/"tests/catalog"),str(home/"tests/sources")]
    from adapters.source import SourceSync
    from adapters.source.class_10 import open_source
    from eaief.catalog import Catalog
    from feed_fixture import feeds
    from ingestion import descriptor
    from scoped_fixture import scoped_fixture
    from source_fixture import claim,provision,publish
    fixture=json.loads(FIXTURE.read_bytes());limits=fixture["limits"];audit=[]
    inputs=ROOT/".runtime/verified";pg=Path(gettempdir())/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    def observe(action,call):
        started=now()
        assert registered["from"]<=started<=registered["until"] and len(audit)<limits["product_observations"]
        try:
            response=call()
        except PermissionError as exc:
            response={"status":"authorization_denied","reason":str(exc)}
        event=dict(action=action,began=started,ended=now(),response=response)
        assert event["ended"]<=registered["until"]
        audit.append(event);save(out/f"observation-{len(audit):02}.json",event)
        return response
    source=out/"source";source.mkdir()
    with provision(home,inputs,pg,source,mappings={"permit":"feed"}) as (clients,admin,viewer,_),feeds(source) as (native,write,requests),ExitStack() as cleanup:
        tenants=fixture["tenants"];ports={};cats={}
        descriptors=[];actor=fixture["actor"]
        def bind(tenant,epoch,observable):
            channel="api" if tenant==tenants[0] else "file";d=descriptor(channel,actor,epoch,observable);d["tenant"]=tenant
            protocol=dict(protocol="loopback-http",port=native["port"],max_response_bytes=10000) if channel=="api" else dict(protocol="json-file",location=native["json"].name)
            value=dict(actor=actor,descriptor=d,epoch=epoch,deletions_observable=observable,**protocol)
            fact=claim(value,epoch,epoch,field="permit",end=2**53-1);del fact["known_until"]
            digest=publish(admin,tenant,channel,"@feed/analyst",fact)
            cats[tenant].capture("@feed/analyst",epoch)
            descriptors.append(dict(tenant=tenant,channel=channel,source_digest=digest,epoch=epoch,deletions_observable=observable))
        endpoint=dict(host="127.0.0.1",port=native["port"],path="/changes",subject=tenants[0])
        save(out/"endpoint-before.json",dict(registered_at=now(),endpoint=endpoint,local_file=native["json"].name))
        write(fixture["initial_events"])
        for t in tenants:
            channel="api" if t==tenants[0] else "file";reg,store,refs=clients[t];cats[t]=Catalog(store,reg,refs[channel])
            bind(t,1,True)
            path=source/(t+".sqlite")
            ports[t]=SourceSync(cats[t],path,source,lambda key:native["token"] if key.startswith("credential-index/") else None)
            cleanup.callback(ports[t].close)
            observe(t+" sync registered source",ports[t].sync)
            observe(t+" read permitted metadata",ports[t].snapshot)
        write(fixture["initial_events"]+fixture["subsequent_events"])
        observe("east pending tombstones",ports[tenants[0]].health)
        observe("east sync after source deletion",ports[tenants[0]].sync)
        observe("east current view after deletion",ports[tenants[0]].snapshot)
        observe("west sync its update",ports[tenants[1]].sync)
        observe("west own identity still live",ports[tenants[1]].snapshot)
        bind(tenants[1],2,False)
        observe("west source without deletion visibility",ports[tenants[1]].sync)
        observe("west health without deletion visibility",ports[tenants[1]].health)
        observe("west hard fact without complete deletion observations",ports[tenants[1]].snapshot)
        query="SELECT tenant,source_key,revision,source_digest,authorized FROM eaief_catalog.source_evidence ORDER BY tenant,revision"
        earlier=list(viewer.execute(query));calls_before=len(requests)
        revoked=admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' "
                              "AND source_key='api' AND entity_id='@feed/analyst' AND authorized").rowcount
        later=list(viewer.execute(query));assert revoked==1
        denied=observe("east ordinary read following withdrawal",ports[tenants[0]].snapshot)
        assert denied["status"]=="authorization_denied" and len(requests)==calls_before
        with closing(sqlite3.connect(native["sql"].as_uri()+"?mode=ro",uri=True)) as db:
            changes=db.execute("SELECT cursor,tenant,id,version,kind,value FROM changes ORDER BY cursor").fetchall()
        save(out/"source-authority.json",dict(endpoint=endpoint,requests=requests,native_changes=changes,registered=descriptors,
             grants_before=earlier,grants_after=later,source_requests_at_revocation=calls_before,
             source_requests_after_ordinary_denial=len(requests),grants_withdrawn=revoked))
    tool=out/"tool";tool.mkdir();label=fixture["receipt_observer"];dbfile=tool/"receiver.sqlite"
    with closing(sqlite3.connect(dbfile)) as db,db:
        db.execute("CREATE TABLE dataset(tenant,key,value)")
        db.execute("CREATE TABLE observations(tenant,principal,object_key,revision INTEGER,transport,tool,receipt,protocol,audience,outcome)")
        db.execute("INSERT INTO dataset VALUES(?,?,?)",(label["tenant"],label["key"],label["dataset"]))
    item={k:label[k] for k in ["transport","tool","audience","receipt"]}
    item.update(protocol="fixture-tool/v1",schema="read-only/v1",credential_mode="delegated_reference")
    policy=dict(tools={label["key"]:dict(item,revision=1,receiver=dbfile.name)})
    def receiver():
        with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True)) as db:
            return db.execute("SELECT * FROM observations").fetchall()
    with scoped_fixture(inputs,pg,tool,"S10",policy=policy) as (catalog,ledger,_,_,_):
        ledger.event(label["tenant"],label["key"],1,item,acl=[label["principal"]])
        port=open_source(catalog,tool);fetch=lambda:port.call("fetch",label["key"])
        before=receiver();observe("tool current independent receipt unavailable",fetch)
        assert receiver()==before==[]
        program=ROOT/"tests/sources/tool_observer.py"
        read=subprocess.run([sys.executable,"-I","-B",str(program),str(dbfile),"CLI","read"],
                            capture_output=True,text=True,check=True,timeout=20)
        assert read.stdout.strip()==label["dataset"]
        after=receiver();observe("read reconciled with actual registered receiver",fetch)
        observe("status repeated without tool re-execution",fetch)
        assert receiver()==after and len(after)==1
        save(out/"receiver-authority.json",dict(declared_receiver="local CLI read; fixture-port",helper=ref(program),
             before=before,after=after,ordinary_read_count=1,no_duplicate_effect=len(after)==1,observed_value=read.stdout.strip()))
    save(out/"audit.json",dict(registered=registered,ended=now(),observations=len(audit),raw=[ref(p) for p in sorted(out.glob("observation-*.json"))],
         consumed=dict(product_observations=len(audit),physical_tool_reads=1,native_source_edits=2,source_grant_revocations=1,external_endpoints=0,external_cost=0)))


def run(out,admission):
    accepted=json.loads(admission.read_bytes())
    grants=accepted["grant"]
    candidate=ROOT/grants["candidate"]["path"]
    assert ref(candidate)==grants["candidate"] and grants["from"]<=now()<grants["until"]
    current=json.loads((RUN/"dispatch/current.json").read_bytes())["ledger"]
    ledger_file=ROOT/current["path"]
    assert ref(ledger_file)==current
    nodes=json.loads(ledger_file.read_bytes())["nodes"]
    holdings={}
    for k in ["ENTRY-I-IDENTITY","ENTRY-I-SOURCE"]:
        subject=ref(admission.with_name(k+".json"))
        holdings[k]=[{"receipt":key,**row} for key,row in nodes[k]["grants"].items()
                     if row["state"]=="ACCEPTED" and row["subject"]==subject]
        assert len(holdings[k])==1
    out.mkdir(exist_ok=False,parents=True)
    with TemporaryDirectory(prefix="eaief-source-007-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        with ZipFile(candidate) as z:
            inv=json.loads(z.read("inventory.json"))
            for name,pin in inv.items():
                path=(home/name).resolve();raw=z.read(name)
                assert path.is_relative_to(home) and sha256(raw).hexdigest()==pin
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
        record=dict(began=now(),authority=ref(admission),central_ledger=current,supplemental_grants=holdings,
                    candidate=ref(candidate),fixture=ref(FIXTURE),runner=ref(Path(__file__).resolve()),
                    **{k:grants[k] for k in ["from","until"]})
        save(out/"protocol.json",record)
        # Run file paths are permanent. All runtime identities and processes are discarded on exit.
        execute(home,out,record)


if __name__=="__main__":
    run(*(Path(s).resolve() for s in sys.argv[1:]))
