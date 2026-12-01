"""Match a fixed native Buildbot run to its signed source batches and durable second-step receipt."""
import ast
import bz2
from collections import defaultdict
from contextlib import closing, ExitStack
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile
import zlib

import rfc8785
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from openpyxl import load_workbook
from verify_system_observed import finish
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
RUN=OUT.parent/"remediation-037/node-work/buildbot/run/002"
FAILED=RUN.parent/"001"
SECOND=SELF.with_name("verify_reference_ci_037.py")


def clock(value):
    return datetime.fromisoformat(value).timestamp()


def stdio(db,step):
    [(log_id,complete,num_lines)]=db.execute("SELECT id,complete,num_lines FROM logs WHERE stepid=? AND name='stdio'",(step,))
    assert complete==1 and num_lines>0
    chunks=db.execute("SELECT first_line,last_line,compressed,content FROM logchunks WHERE logid=? ORDER BY first_line",(log_id,)).fetchall()
    cursor=0
    pieces=[]
    for first,last,kind,data in chunks:
        assert cursor==first and last>=first
        if kind==1:
            data=zlib.decompress(data)
        elif kind==2:
            data=bz2.decompress(data)
        else:
            assert kind==0
        assert len(data.splitlines())==last-first+1
        pieces.append(data)
        cursor=last+1
    assert cursor==num_lines
    return b"".join(pieces)


def native_build(database,builder_name,worker_name):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
        [(build,builder,worker,request,result,start,end)]=db.execute(
            "SELECT id,builderid,workerid,buildrequestid,results,started_at,complete_at FROM builds")
        assert result==0 and 0<start<=end
        assert db.execute("SELECT name FROM builders WHERE id=?",(builder,)).fetchall()==[(builder_name,)]
        assert db.execute("SELECT name FROM workers WHERE id=?",(worker,)).fetchall()==[(worker_name,)]
        [(buildset,ref_builder,complete,code,queued,finished)]=db.execute(
            "SELECT buildsetid,builderid,complete,results,submitted_at,complete_at FROM buildrequests WHERE id=?",(request,))
        [(reason,set_complete,set_code,set_start,set_end)]=db.execute(
            "SELECT reason,complete,results,submitted_at,complete_at FROM buildsets WHERE id=?",(buildset,))
        [(value,)]=db.execute("SELECT property_value FROM buildset_properties WHERE buildsetid=? AND property_name='scheduler'",(buildset,))
        name,source=json.loads(value)
        assert name=="isolated-report-revision" and source=="Scheduler" and name in reason
        assert db.execute("SELECT enabled FROM schedulers WHERE name=?",(name,)).fetchall()==[(1,)]
        assert ref_builder==builder and (complete,code,set_complete,set_code)==(1,0,1,0)
        assert set_start<=queued<=start<=end<=finished<=set_end
        steps=db.execute("SELECT id,number,name,results,started_at,complete_at FROM steps WHERE buildid=? ORDER BY number",(build,)).fetchall()
        assert [(r[1],r[2],r[3]) for r in steps]==[(0,"worker_preparation",0),(1,"publish-and-rollback",0),(2,"independent-recipient-readback",0)]
        cursor=start
        for step in steps:
            assert cursor<=step[4]<=step[5]<=end
            cursor=step[5]
        publish,readback=[stdio(db,r[0]) for r in steps[1:]]
        return dict(build=build,build_request=request,buildset=buildset,scheduler=name,reason=reason,worker=worker_name,
            builder=builder_name,started_at=start,ended_at=end,steps=steps),publish,readback


def source_facts(archive,label,team):
    # Reconstruct the temporal join and production-day filter in Python, independently of the worker's SQL.
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(archive.read("replicas/"+label+".sqlite"))
        facts={t:db.execute("SELECT * FROM "+t+" ORDER BY rowid").fetchall() for t in ("work_fact","time_fact","employee_dim")}
    watermark=sha256(json.dumps(facts,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    eligible={(employee,day) for _,employee,day,mode,_ in facts["time_fact"] if mode=="production"}
    assignments=defaultdict(list)
    for employee,assigned,start,end in facts["employee_dim"]:
        assignments[employee].append((assigned,start,end))
    values=defaultdict(int)
    for _,employee,day,mode,units in facts["work_fact"]:
        if mode=="production" and (employee,day) in eligible:
            teams=[assigned for assigned,start,end in assignments[employee] if start<=day<end]
            assert len(teams)<=1
            if teams==[team]:
                values[day[:7]]+=units
    return watermark,sorted(values.items())


def workbook_values(blob):
    with BytesIO(blob) as stream,closing(load_workbook(stream,read_only=True,data_only=True)) as book:
        assert book.sheetnames==["Sheet1"]
        rows=book.active.iter_rows(min_row=4,min_col=2,max_col=3,values_only=True)
        return [tuple(r) for r in rows if any(x is not None for x in r)]


def source_series(group,candidate):
    inputs=read(group/"events.json")
    assert inputs["candidate"]==candidate["sha256"] and len(inputs["deliveries"])==11
    by_sequence={q["native"]["seq"]:q for q in inputs["deliveries"]}
    assert set(by_sequence)==set(range(1,12))
    result=[]
    stamp_series=[]
    with ExitStack() as stack:
        arc=stack.enter_context(ZipFile(group/"native.zip"))
        owner,journal=[stack.enter_context(closing(sqlite3.connect(":memory:"))) for _ in range(2)]
        owner.deserialize(arc.read("public-role-authority.sqlite"))
        journal.deserialize(arc.read("release-journal.sqlite"))
        db=stack.enter_context(closing(sqlite3.connect((group/"recipient.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)))
        for conn in (owner,journal,db):
            assert conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
        [(tenant,actor,team,sub,recipient,inbox,begin,stop,max_count)]=owner.execute(
            "SELECT tenant,actor,team,subscription,recipient,inbox,starts,ends,max_deliveries FROM report_subscription")
        assert (tenant,actor,team,sub,recipient,max_count)==("site_east","analyst","A","audit","reference-recipient",11)
        assert Path(inbox).resolve()==(group/"recipient.sqlite").resolve()
        assert db.execute("SELECT * FROM inbox_identity").fetchall()==[(recipient,)]
        assert {r[0] for r in owner.execute("SELECT method FROM team_access WHERE tenant=? AND actor=? AND team=?",
            (tenant,actor,team))}=={"read","build","publish"}
        keys=dict(owner.execute("SELECT role,public_key FROM role_key WHERE tenant=?",(tenant,)))
        assert set(keys)=={"ci","release"} and len(set(keys.values()))==2
        changes=journal.execute("SELECT seq,prior,next,verb,receipt FROM changes WHERE tenant=? AND team=? ORDER BY seq",(tenant,team)).fetchall()
        assert [r[0] for r in changes]==list(range(1,12))
        assert journal.execute("SELECT count(*) FROM sent_subscription").fetchone()==(11,)
        assert db.execute("SELECT count(*) FROM report_delivery").fetchone()==(11,)
        previous=None
        for seq,prior,image,verb,receipt in changes:
            event=by_sequence[seq]
            assert prior==previous and event["image"]==image and event["verb"]==verb
            auth=json.loads(receipt)
            req=auth["approval"]
            for key,public_key in keys.items():
                Ed25519PublicKey.from_public_bytes(public_key).verify(bytes.fromhex(auth[key]),rfc8785.dumps(req))
            assert (req["tenant"],req["team"],req["previous"],req["verb"])==(tenant,team,prior,verb)
            [(binding,content)]=journal.execute("SELECT binding,content FROM image WHERE id=?",(image,))
            assert sha256(binding).hexdigest()==image
            image_record=json.loads(binding)
            label=req["watermark"]
            assert (image_record["tenant"],image_record["team"],image_record["version"],image_record["build"])==(tenant,team,label,req["build"])
            h=sha256(content).hexdigest()
            assert journal.execute("SELECT recipient,image,sha256 FROM sent_subscription WHERE tenant=? AND subscription=? AND release_seq=?",
                (tenant,sub,seq)).fetchall()==[(recipient,image,h)]
            [(inbox_team,to,version,actual,sha,delivered,book)]=db.execute(
                "SELECT team,recipient,version,image,content_sha256,delivered_at,workbook FROM report_delivery WHERE tenant=? AND subscription=? AND release_seq=?",
                (tenant,sub,seq))
            assert (inbox_team,to,version,actual,sha,book)==(team,recipient,label,image,h,content)
            published=clock(event["published"])
            received=clock(event["received"])
            assert req["start"]<=published<=delivered<=received<=req["end"] and begin<=delivered<=stop
            native=event["native"]
            assert (native["subscription"],native["recipient"],native["team"],native["watermark"],native["sha256"])==(sub,recipient,team,label,h)
            mark,expected=source_facts(arc,label,team)
            output=image_record["output"]
            assert output["sha256"]==h and output["source_watermark"]==mark==event["watermark"]
            assert workbook_values(content)==expected==[tuple(r) for r in output["rows"]] and len(expected)==2
            if verb=="rollback":
                assert result and image==result[0]["image"] and label=="round-00"
            result.append(dict(group=group.name,seq=seq,verb=verb,image=image,watermark=mark,rows=[list(r) for r in expected],workbook=h))
            stamp_series.append((published,received))
            previous=image
        assert journal.execute("SELECT id FROM active WHERE tenant=? AND team=?",(tenant,team)).fetchall()==[(previous,)]
    return result,stamp_series


def verify():
    end=ref(RUN/"end.json")
    execution=read(checked(end))
    reg=execution["registration"]
    plan=read(checked(reg))
    candidate=execution["candidate"]
    assert candidate==plan["candidate"]==ref(OUT.parent/"release-024/candidate/EAIEF-REF.zip") and not plan["smoke"]
    assert plan["oracle"]==ref(SECOND)
    first_plan=ref(FAILED/"registration.json")
    first_db=ref(FAILED/"ci.sqlite")
    assert read(checked(first_plan))["candidate"]==candidate
    diagnostic=ref(FAILED/"native/group-01/diagnostic.txt")
    assert b"The current directory is invalid" in checked(diagnostic).read_bytes()
    with closing(sqlite3.connect(checked(first_db).as_uri()+"?mode=ro&immutable=1",uri=True)) as prior:
        assert prior.execute("SELECT results FROM builds").fetchall()==[(2,)]
        assert prior.execute("SELECT name,results FROM steps ORDER BY number").fetchall()==[("worker_preparation",0),("publish-and-rollback",2)]
    for k in ("driver","fixture_runner","tool_supply","settings"):
        checked(plan[k])
    retry=ref(RUN.parent.parent/"run-002-binding.json")
    bridge=read(checked(retry))
    assert bridge["attempt"]=="run/002" and bridge["program"]==plan["driver"]==ref(SELF.with_name("retry_ci_workdir_037.py"))
    assert bridge["failed_database"]==first_db and bridge["prior"]==first_plan and diagnostic in bridge["errors"]
    for pin in (bridge["base"],bridge["prior_contract"],bridge["failed_trace"],*bridge["errors"]):
        checked(pin)
    assert Path(plan["fixture_runner"]["path"]).name.encode() in checked(plan["settings"]).read_bytes()
    ci,publog,checklog=native_build(checked(execution["database"]),plan["builder"],plan["worker"])
    assert int(clock(execution["started_at"]))<=ci["started_at"]<=ci["ended_at"]<=int(clock(execution["ended_at"]))
    assert Path(plan["driver"]["path"]).name.encode() in publog and b"publish" in publog and SECOND.name.encode() in checklog
    assert execution["readback"]==ref(RUN/"readback.json")
    out=[ast.literal_eval(line[1:].decode()) for line in checklog.splitlines() if line.startswith(b"o{")]
    assert out==[execution["readback"]]
    second=read(checked(execution["readback"]))
    assert second["program"]==plan["oracle"]
    summary=read(checked(execution["summary"]))
    plan2=read(checked(execution["protocol"]))
    assert plan2["candidate"]==summary["candidate"]==candidate["sha256"]
    groups=sorted((RUN/"native").glob("group-*"))
    assert [g.name for g in groups]==[f"group-{i:02}" for i in range(1,31,5)]
    expected=[]
    raw=[]
    for group in groups:
        series,times=source_series(group,candidate)
        expected.extend(series)
        assert all(ci["steps"][1][4]<=t1<=t2<ci["steps"][1][5]+1 for t1,t2 in times)
        raw.extend(ref(group/f) for f in ("events.json","native.zip","recipient.sqlite"))
    assert raw==second["raw"] and expected==second["series"] and len(expected)==66
    assert sorted((x["path"],x["sha256"]) for x in summary["groups"])==sorted(
        (checked(pin).relative_to(RUN/"native").as_posix(),pin["sha256"]) for pin in raw)
    changes=[r["watermark"] for r in expected if r["verb"]=="deploy" and r["seq"]>1]
    assert len(changes)==len(set(changes))==30 and sum(r["verb"]=="rollback" for r in expected)==30
    assert (summary["received_deliveries"],summary["rounds"],summary["round_rollbacks"])==(66,30,30)
    support=immutable(RUN/"verified-buildbot-receipts.json",dict(recalculator=ref(SELF),candidate=candidate,registration=reg,execution=end,
        failed_attempt=dict(registration=first_plan,database=first_db,diagnostic=diagnostic),physical_build=ci,
        readback_digest_from_worker_stdout=out[0],first_step_log_sha256=sha256(publog).hexdigest(),
        second_step_log_sha256=sha256(checklog).hexdigest(),signed_deliveries=66,distinct_changed_source_watermarks=30,
        rollbacks=30,physical_source_key_values=132,independent_source_queries=len(expected),business_scope="self-hosted isolated Buildbot only"))
    return finish("reference-ci-037",SELF,reg,end,[("W08-T03","PARTIAL",
        "Native Buildbot persisted its periodic scheduler, request, worker preparation, publisher and separate receiver readback. Worker stdout binds the readback artifact SHA. Both signatures, recipient and approval windows, source facts, workbook and subscriber bytes reconcile for 66 releases, 30 restored images and 132 value checks.",support)],
        plan["dataset"],[support,retry,first_plan,first_db,diagnostic,execution["database"],execution["controller"],execution["readback"],execution["summary"],execution["protocol"],*raw],
        execution["started_at"],execution["ended_at"],[end],"Isolated offline self-hosted Buildbot with real native worker, dbt, report renderer, source and subscriber databases.")


if __name__=="__main__":
    print(verify())
