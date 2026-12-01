"""Measure scoped unnumbered catalog search and source truth through the default S02 adapter."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/"ops"),str(Path(__file__).resolve().parent)]
from assess_reference_admission import OUT, REVIEWER, content, read, ref, write
from scoped_retest import checkpoint

FOLDER = OUT / "catalog-discovery-006"
KEY = "TRIAL-I-SOURCE"


def measure(product, work):
    sys.path[:0] = [str(product),str(product/"src"),str(product/"tests/catalog")]
    from adapters.source.class_2 import open_source
    from adapters.source._source_port import SourceLedger, Unavailable
    from eaief.catalog import Catalog
    from source_fixture import claim, provision, publish
    domain = read(FOLDER / "catalog-domain.json")
    rows = domain["rows"]
    tenants = ["site_east", "site_west"]
    stream = SourceLedger(work/"stream.sqlite",authoritative_deletion_scope="S02")
    records = work / "native.sqlite"
    with closing(sqlite3.connect(records)) as conn,conn:
        conn.execute("CREATE TABLE native_record(tenant,object_id,revision INTEGER,principal,body BLOB,PRIMARY KEY(tenant,object_id,revision,principal))")

    def observe(fn):
        try:
            return dict(status="ok",value=fn())
        except Unavailable as exc:
            return dict(status="unavailable",reason=str(exc))

    def emit(row, version, *, previous=False):
        key,tenant = row["key"],row["tenant"]
        native = dict(asset_id=key,published_revision=version,owner="Retired material" if previous else row["active_owner"],
                      parents=["Former program"] if previous else row["active_parents"],locator=f"catalog://{key}@{version}")
        buf = json.dumps(native,ensure_ascii=False,sort_keys=True).encode()
        with closing(sqlite3.connect(records)) as conn,conn:
            conn.execute("INSERT INTO native_record VALUES(?,?,?,?,?)",(tenant,key,version,"analyst",buf))
        stream.event(tenant,key,version,dict(native_sha256=sha256(buf).hexdigest()),acl=["other"] if row["denied"] else ["analyst"])

    policy = dict(scopes=["assets:read"],min_revision=1,record_store=records.name)
    out = dict(prior={},tenants={},after_coverage={},terminal=None,pg=None)
    pg = Path(gettempdir()) / "eaief-dev-51fad9a6/core-pg/pgsql/bin"
    with provision(product,ROOT/".runtime/verified",pg,work,mappings={"permit":"adapter"}) as (clients,admin,observer,_):
        ports = {}
        for tenant in tenants:
            reg,storage,refs = clients[tenant]
            catalog = Catalog(storage,reg,refs["file"])
            grant = dict(actor="analyst",epoch=1,class_id="S02",scope="S02",ledger=stream.path.name,policy=policy)
            claim_row = claim(grant,1,1,end=2**53-1,field="permit")
            del claim_row["known_until"]
            publish(admin,tenant,"file","@adapter/analyst",claim_row)
            catalog.capture("@adapter/analyst",1)
            stream.grant(tenant,"analyst",1,"S02",True)
            stream.declare_deletion_coverage(tenant,0)
            ports[tenant] = open_source(catalog,work)
        for row in rows:
            emit(row,1,previous=row["late_corrected"])
        for row in rows:
            tenant,key = row["tenant"],row["key"]
            if row["late_corrected"]:
                out["prior"][tenant] = ports[tenant].call("fetch",key)
                emit(row,2)
            elif row["withdrawn"]:
                stream.event(tenant,key,2,{},"delete",acl=["analyst"])
            elif row["stale_only"]:
                stream.event(tenant,key,2,dict(native_sha256="0"*64),acl=["analyst"])
        for tenant in tenants:
            port = ports[tenant]
            found = port.call("discover")
            out["tenants"][tenant] = dict(health=port.call("health"),discover=found,
                searches={q["id"]:port.call("search",needle=q["text"]) for q in domain["queries"]},
                direct={key:port.call("fetch",key) for key in found})
        stream.declare_deletion_coverage("site_east",None)
        out["after_coverage"]["east_search"] = observe(lambda:ports["site_east"].call("search",needle=domain["queries"][0]["text"]))
        out["after_coverage"]["east_discover"] = observe(lambda:ports["site_east"].call("discover"))
        out["after_coverage"]["east_health"] = observe(lambda:ports["site_east"].call("health"))
        out["after_coverage"]["west_health"] = observe(lambda:ports["site_west"].call("health"))
        stream.grant("site_east","analyst",2,"S02",False)
        out["terminal"] = observe(lambda:ports["site_east"].call("discover"))
        out["pg"] = observer.execute("SELECT tenant,source_key,entity_id,revision,source_digest,authorized FROM eaief_catalog.source_evidence ORDER BY tenant,source_key,entity_id,revision").fetchall()
        out["cluster"] = str(admin.execute("SELECT system_identifier FROM pg_control_system()").fetchone()[0])
    (work/"observed.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")


def run():
    subject = read(FOLDER / "ENTRY-I-SOURCE.json")
    auth = ref(FOLDER / "ENTRY-I-SOURCE-authorization.json")
    grant = subject["grant"]
    content(grant["candidate"])
    begin = checkpoint(KEY,FOLDER,"ENTRY-I-SOURCE")
    output = FOLDER / "run-001"
    output.mkdir(exist_ok=False)
    write(output/"start.json",begin)
    with TemporaryDirectory(prefix="cd6-") as scratch:
        work = Path(scratch).resolve()
        product = work/"app"
        native = work/"source"
        product.mkdir()
        native.mkdir()
        with ZipFile(ROOT / grant["candidate"]["path"]) as z:
            for name,pin in json.loads(z.read("inventory.json")).items():
                dest = (product/name).resolve()
                assert dest.is_relative_to(product)
                buf = z.read(name)
                assert sha256(buf).hexdigest() == pin
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(buf)
        result = subprocess.run([sys.executable,"-I","-B","-X","utf8",__file__,"--inner",str(product),str(native)],
                                encoding="utf8",errors="replace",capture_output=True,timeout=300)
        write(output/"command.json",dict(exit_code=result.returncode,stdout=result.stdout,stderr=result.stderr))
        result.check_returncode()
        for name in ["observed.json","stream.sqlite","native.sqlite"]:
            shutil.copyfile(native/name,output/name)
    end = checkpoint(KEY,FOLDER,"ENTRY-I-SOURCE")
    write(output/"end.json",end)
    fields = {k:grant[k] for k in ["environment","tenant","account","operation","oracle"]}
    permit = write(output/"permit.json",dict(**fields,start=begin,finish=end,authority=auth))
    raw = {name:ref(output/name) for name in ["observed.json","stream.sqlite","native.sqlite","command.json"]}
    print(write(output/(KEY+".json"),dict(node=KEY,producer=REVIEWER,environment=grant["environment"],candidate=grant["candidate"],
        dataset_manifest=subject["dataset_manifest"],data_origin="SYNTHETIC",operations=grant["operation"],execution_permit=permit,
        evidence=raw,scope="Two named isolated native source accounts and their live catalog records; QA labels remain outside this runner.")))


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1] == "--inner":
        measure(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        run()
