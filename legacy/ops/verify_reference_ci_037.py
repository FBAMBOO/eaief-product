"""Corroborate signed source, workbook and physical inbox series with the Buildbot master's own database."""
from contextlib import ExitStack,closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from verify_report_delta_receiver_037 import sheet_rows,source_rows
from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
AREA=OUT.parent/"remediation-037/node-work/buildbot"


def readback(native,dest):
    series=[];raw=[]
    for directory in sorted(native.glob("group-*")):
        events=read(directory/"events.json")
        raw.extend(ref(directory/name) for name in ("events.json","native.zip","recipient.sqlite"))
        with ExitStack() as stack:
            archive=stack.enter_context(ZipFile(directory/"native.zip"))
            journal,keys=[stack.enter_context(closing(sqlite3.connect(":memory:"))) for _ in range(2)]
            journal.deserialize(archive.read("release-journal.sqlite"))
            keys.deserialize(archive.read("public-role-authority.sqlite"))
            inbox=stack.enter_context(closing(sqlite3.connect((directory/"recipient.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)))
            rows=journal.execute("select seq,tenant,team,prior,next,verb,receipt from changes order by seq").fetchall()
            assert len(rows)==len(events["deliveries"])==11
            for (seq,tenant,team,prior,image,verb,b),event in zip(rows,events["deliveries"],strict=True):
                auth=json.loads(b);grant=auth["approval"]
                assert (grant["team"],grant["tenant"],grant["previous"],grant["verb"])==(team,tenant,prior,verb)
                for role in ("ci","release"):
                    [(pk,)]=keys.execute("select public_key from role_key where tenant=? and role=?",(tenant,role))
                    Ed25519PublicKey.from_public_bytes(pk).verify(bytes.fromhex(auth[role]),rfc8785.dumps(grant))
                [(binding,workbook)]=journal.execute("select binding,content from image where id=?",(image,))
                assert sha256(binding).hexdigest()==image and event["image"]==image and event["verb"]==verb
                value=sha256(workbook).hexdigest()
                assert inbox.execute("select image,content_sha256,workbook from report_delivery where release_seq=?",(seq,)).fetchall()==[(image,value,workbook)]
                mark,expected=source_rows(archive,grant["watermark"],team)
                assert mark==event["watermark"] and sheet_rows(workbook)==expected and len(expected)==2
                series.append(dict(group=directory.name,seq=seq,verb=verb,image=image,watermark=mark,rows=expected,workbook=value))
    changes=[r for r in series if r["verb"]=="deploy" and r["seq"]>1]
    restores=[r for r in series if r["verb"]=="rollback"]
    assert len(series)==66 and len({r["watermark"] for r in changes})==len(changes)==len(restores)==30
    for group in {r["group"] for r in series}:
        run=[r for r in series if r["group"]==group]
        assert all(r["image"]==run[0]["image"] and r["watermark"]==run[0]["watermark"] for r in run if r["verb"]=="rollback")
    return immutable(dest,dict(program=ref(SELF),raw=raw,series=series,changed_watermarks=30,rollback_readbacks=30,verified_key_values=132))


def verify():
    runs=[p for p in (AREA/"run").glob("*/end.json")]
    assert len(runs)==1
    end=ref(runs[0]);exec_=read(checked(end));reg=exec_["registration"];plan=read(checked(reg))
    assert not plan["smoke"] and plan["candidate"]==exec_["candidate"]==ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip")
    test=runs[0].parent;rx=read(checked(exec_["readback"]))
    assert exec_["readback"]==readback(test/"native",test/"readback.json") and read(checked(exec_["summary"]))["received_deliveries"]==66
    assert read(checked(exec_["protocol"]))["candidate"]==plan["candidate"]["sha256"]
    for label in ("driver","oracle","tool_supply","fixture_runner","settings"):checked(plan[label])
    with closing(sqlite3.connect(checked(exec_["database"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        [(build,builder,worker,result,start,stop)]=db.execute("select id,builderid,workerid,results,started_at,complete_at from builds")
        assert result==0 and 0<start<=stop
        assert db.execute("select name from builders where id=?",(builder,)).fetchone()==(plan["builder"],)
        assert db.execute("select name from workers where id=?",(worker,)).fetchone()==(plan["worker"],)
        steps=db.execute("select name,results,started_at,complete_at from steps where buildid=? order by number",(build,)).fetchall()
        assert [s[:2] for s in steps]==[("publish-and-rollback",0),("independent-recipient-readback",0)]
        assert all(start<=s[2]<=s[3]<=stop for s in steps)
    finding=immutable(test/"independent-review.json",dict(program=ref(SELF),registration=reg,execution=end,build=build,steps=steps,
        builder=plan["builder"],worker=plan["worker"],deliveries=len(rx["series"]),rollbacks=rx["rollback_readbacks"],checked_values=rx["verified_key_values"]))
    return finish("reference-ci-037",SELF,reg,end,[("W08-T03","PARTIAL",
        "An isolated Buildbot master scheduled the 024 product and performed 66 signed report deliveries and 30 verified rollbacks across six batches. A distinct second CI step read the physical receipts and matched all 132 source values. The enterprise Fabric/OneLake, deployed SSRS service and ADO project remain separate subjects.",finding)],
        plan["dataset"],[finding,exec_["database"],exec_["readback"],exec_["controller"],*rx["raw"]],exec_["started_at"],exec_["ended_at"],[end],
        "Dedicated self-hosted Buildbot with its own local worker and native job history, offline synthetic SQLite/dbt/RDL reference sources.")


if __name__=="__main__":
    if sys.argv[1:2]==["readback"]:print(readback(*(Path(x).resolve() for x in sys.argv[2:])))
    else:print(verify())
