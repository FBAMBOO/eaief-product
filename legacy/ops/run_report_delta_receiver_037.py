"""Carry signed, received report rows into real local Delta transactions and exercise replay."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_report_delta_publisher_037 import AREA, LAKE, NATIVE, TEMP, now
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable

RUN = AREA / "receiver"
TABLES = RUN / "tables"
SELF = Path(__file__).resolve()
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def events(group):
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    published = read(group / "events.json")
    with closing(sqlite3.connect((group/"recipient.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as inbox, \
            closing(sqlite3.connect(":memory:")) as journal, closing(sqlite3.connect(":memory:")) as owner, \
            ZipFile(group/"native.zip") as archive:
        journal.deserialize(archive.read("release-journal.sqlite"))
        owner.deserialize(archive.read("public-role-authority.sqlite"))
        for event in published["deliveries"]:
            seq = event["native"]["seq"]
            tenant, subscription, image, h = event["registered"]["tenant"], event["native"]["subscription"], event["image"], event["native"]["sha256"]
            [carrier] = inbox.execute("SELECT team,recipient,version,workbook FROM report_delivery WHERE subscription=? AND release_seq=?", (subscription, seq))
            team, recipient, version, workbook = carrier
            [entry] = journal.execute("SELECT prior,next,verb,receipt FROM changes WHERE tenant=? AND team=? AND seq=?", (tenant, team, seq))
            prior, installed, action, receipt = entry
            assert installed == image and sha256(workbook).hexdigest() == h
            assert journal.execute("SELECT recipient,image,sha256 FROM sent_subscription WHERE tenant=? AND subscription=? AND release_seq=?", (tenant,subscription,seq)).fetchall()==[(recipient,image,h)]
            auth = json.loads(receipt)
            request = auth["approval"]
            assert (request["tenant"],request["team"],request["previous"],request["watermark"],request["verb"])==(tenant,team,prior,version,action)
            for role in ("ci","release"):
                [(key,)] = owner.execute("SELECT public_key FROM role_key WHERE tenant=? AND role=?", (tenant,role))
                Ed25519PublicKey.from_public_bytes(key).verify(bytes.fromhex(auth[role]),rfc8785.dumps(request))
            [(binding,payload)] = journal.execute("SELECT binding,content FROM image WHERE id=?", (image,))
            assert sha256(binding).hexdigest()==image and payload==workbook
            watermark=json.loads(binding)["output"]["source_watermark"]
            with ZipFile(BytesIO(workbook)) as zipped:
                sheet=ElementTree.fromstring(zipped.read("xl/worksheets/sheet1.xml"))
            rows=[]
            for line in sheet.findall(".//s:sheetData/s:row",NS):
                cells=line.findall("s:c",NS)
                if int(line.attrib["r"])<4 or not cells:
                    continue
                period,value=cells
                rows.append(dict(team=team,month=period.find("s:is/s:t",NS).text,units=int(value.find("s:v",NS).text),
                                 source_watermark=watermark,workbook_sha256=h))
            assert rows and len({r["month"] for r in rows})==len(rows)
            yield dict(group=group.name,seq=seq,tenant=tenant,team=team,recipient=recipient,version=version,
                       verb=action,image=image,authorization_sha256=sha256(receipt).hexdigest(),rows=rows)


def transact(path, seq, registry):
    import pyarrow as pa
    from deltalake import CommitProperties, DeltaTable, write_deltalake
    task=registry.get(seq)
    if task is None:
        raise PermissionError("No received signed release for this sequence")
    dt=DeltaTable(path) if DeltaTable.is_deltatable(path) else None
    if dt is not None:
        for rec in dt.history():
            if int(rec["release_seq"])==seq:
                assert rec["authorization_sha256"]==task["authorization_sha256"] and rec["image"]==task["image"]
                return rec["version"]
    old_version=dt.version() if dt is not None else -1
    assert old_version+2==seq
    attrs={k:str(task[k]) for k in ("group","tenant","team","recipient","verb","image","authorization_sha256")}
    commit=CommitProperties(custom_metadata=dict(attrs,release_seq=str(seq),release_version=task["version"]))
    if task["verb"]=="rollback":
        [base]=[entry for entry in dt.history() if entry["image"]==task["image"] and entry["verb"]=="deploy"]
        dt.restore(base["version"],commit_properties=commit)
    else:
        assert task["verb"]=="deploy"
        write_deltalake(path,pa.Table.from_pylist(task["rows"]),mode="overwrite" if dt is not None else "error",commit_properties=commit)
    return DeltaTable(path).version()


def receiver():
    from deltalake import DeltaTable
    records=read(RUN/"authorized.json")
    observations=[]
    for group in sorted({x["group"] for x in records}):
        path=TABLES/group
        registry={e["seq"]:e for e in records if e["group"]==group}
        for seq,task in sorted(registry.items()):
            started=now()
            version=transact(path,seq,registry)
            current=DeltaTable(path)
            assert current.version()==version==seq-1
            rows=sorted(current.to_pyarrow_table().to_pylist(),key=lambda r:r["month"])
            assert rows==task["rows"]
            assert transact(path,seq,registry)==version and DeltaTable(path).version()==version
            observations.append(dict(group=group,seq=seq,version=version,started=started,finished=now(),
                                     history=next(iter(current.history(limit=1))),observed=rows))
        count=DeltaTable(path).version()
        assert transact(path,2,registry)==1 and DeltaTable(path).version()==count
        try:
            transact(path,max(registry)+1,registry)
        except PermissionError:
            assert DeltaTable(path).version()==count
        else:
            raise AssertionError("Unregistered sequence changed destination")
        observations.append(dict(group=group,old_retry_seq=2,old_retry_version=1,unregistered=max(registry)+1,
                                 unchanged_version=count,finished=now()))
    immutable(RUN/"observations.json",observations)


def main():
    endpoint=NATIVE.parent/"end.json"
    previous=read(endpoint)
    for item in previous["raw"]:
        checked(item)
    RUN.mkdir(parents=True,exist_ok=True)
    plan=RUN/"registration.json"
    reg=immutable(plan,dict(registered_at=read(plan)["registered_at"] if plan.exists() else now(),
        driver=ref(SELF),candidate=previous["candidate"],publisher=ref(endpoint),dataset=read(checked(previous["registration"]))["dataset"],
        storage="isolated local Delta Lake using the previously qualified delta-rs runtime, offline",
        rule="From signed images and actual delivered workbooks, materialize all six destinations through every published version. Compare two business keys per version to physical source and a reader of transaction log plus Parquet. Native restore must return the earlier snapshot, duplicate/late replay and unregistered sequence must leave the physical table version unchanged."))
    end=RUN/"end.json"
    if end.exists():
        data=read(end)
        assert data["registration"]==reg
        for p in [data["authorized"],data["observations"],*data["physical_files"]]:
            checked(p)
        return ref(end)
    started=now()
    authorized=immutable(RUN/"authorized.json",[row for group in sorted(NATIVE.glob("group-*")) for row in events(group)])
    assert len(read(checked(authorized)))==66
    with (RUN/"stdout.log").open("ab") as log:
        subprocess.run([LAKE,"-I","-B","-X","utf8",SELF,"worker"],check=True,stdout=log,stderr=subprocess.STDOUT)
    files=[ref(p) for p in sorted(TABLES.rglob("*")) if p.is_file()]
    return immutable(end,dict(registration=reg,candidate=previous["candidate"],started_at=started,ended_at=now(),
                               authorized=authorized,observations=ref(RUN/"observations.json"),physical_files=files))


if __name__=="__main__":
    if sys.argv[1:]==["worker"]:
        receiver()
    else:
        print(main())
