"""Re-evaluate the same task and previously delivered context after a native source withdrawal."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir


def trial(home,out,data):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    inputs=home/".runtime/verified"
    case=next(v for v in json.loads(data.read_bytes()) if v["case"]=="2812b1e774dc20")
    task=case["case"]
    temp=Path(gettempdir()).resolve()
    meter=LocalModel(inputs,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    with TemporaryDirectory(dir=home) as scratch,authority(inputs,temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(scratch),[case]) as env:
        archive=Path(scratch)/"contexts.sqlite"
        def product():
            return ContextService(env["catalog"],env["gate"],archive,meter.tokenize,env["resolve_credential"])
        def history():
            with closing(sqlite3.connect(archive.as_uri()+"?mode=ro",uri=True)) as db:
                return [dict(tenant=t,actor=a,id=i,revision=r,semantic=s,archived_sha256=sha256(b).hexdigest())
                        for t,a,i,r,s,b in db.execute("SELECT tenant,actor,id,revision,semantic_pin,package FROM contexts WHERE task=? ORDER BY rowid",(task,))]
        svc=product()
        ref=svc.prepare(task,case["question"],"reference")
        initial=svc.reopen(ref)
        original=history()
        svc.deliver(ref)
        dispatched=len(env["receiver"])
        assert dispatched==1
        value=next(v for v in initial["documents"] if v["kind"]=="value")
        entity=value["source_ref"]["id"]
        rows=env["db"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND entity_id=%s AND authorized",(entity,)).rowcount
        native=env["observer"].execute("SELECT authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id=%s",(entity,)).fetchall()
        assert rows>0 and native and not any(v[0] for v in native)
        reopened=product()
        blocked={}
        for op in ("reopen","deliver"):
            try: getattr(reopened,op)(ref)
            except (PermissionError,ValueError) as error: blocked[op]=str(error)
            else: raise AssertionError(op)
        try:
            updated=reopened.prepare(task,case["question"],"reference")
            packet=reopened.reopen(updated)
            assessment=dict(status="re-evaluated",new_ref=updated,source_ids=[v["source_ref"]["id"] for v in packet["documents"]])
            assert entity not in assessment["source_ids"]
        except (PermissionError,ValueError) as error:
            assessment=dict(status="blocked",reason=str(error))
        current=history()
        assert original[0]==current[0] and len(env["receiver"])==dispatched
        observation=dict(task=task,original_ref=ref,withdrawn=entity,source_rows=native,original_history=original,
                         history_after=current,old_context=blocked,task_recalculation=assessment,received_before=dispatched,
                         received_after=len(env["receiver"]),received_digests=[r["sha256"] for r in env["receiver"]])
        (out/"observations.json").write_text(json.dumps(observation,indent=2),"utf8")


def run():
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import system_dispatch as d
    from reference_dispatch import atomic, decode, encoded, read, ref, require
    sys.path.insert(0,str(d.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    pointer=decode((d.QUEUE/"current.json").read_bytes())["ledger"]
    book=read(pointer)
    key="W12-A04"
    scope=book["nodes"]["S-SCOPE-"+key]
    require(not book["nodes"][key]["waiting_on"] and scope["state"]=="AUTO_ADMITTED","Missing scope")
    base=d.RUN/"acceptance/context-withdrawal"
    base.mkdir(parents=True,exist_ok=True)
    with d.case_writer(base):
        out=base/("run-%03d"%(len(list(base.glob("run-*")))+1))
        out.mkdir()
    clock=datetime.now(timezone.utc)
    data=d.ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json"
    plan=dict(node=key,revision=d.REVISION,candidate=book["reference_candidate"],ledger=pointer,scope=scope["receipt"],
              cards=ref(d.BASE/"tasks/session_cards.json"),case="T-AC04-N",data=ref(data),runner=ref(Path(__file__).resolve()),
              isolation="Local model receiver, source authority, native context store",registered_at=clock.isoformat(),
              until=(clock+timedelta(minutes=10)).isoformat(),expected=dict(old_read="refused",old_delivery="refused",historical="retained",
                    new_delivery=0,re_evaluation="missing withdrawn source or blocked"))
    atomic(out/"registration.json",encoded(plan))
    end=dict(registration=ref(out/"registration.json"),started_at=d.stamp())
    try:
        temp=Path(gettempdir()).resolve()
        with TemporaryDirectory(prefix="e3time-") as t:
            home=Path(t).resolve()
            candidate_env.CANDIDATE=d.ROOT/plan["candidate"]["path"]
            candidate_env.stage(home,"trial")
            sub=subprocess.run([temp/"e3q11a/service/python.exe","-I","-B","-X","utf8",__file__,home,out,data],cwd=home,
                               capture_output=True,timeout=450,env=dict(os.environ,TMP=str(temp),TEMP=str(temp)))
            atomic(out/"output.log",sub.stdout+sub.stderr)
            require(sub.returncode==0,"See "+str(out/"output.log"))
        end.update(outcome="OBSERVED",raw=[ref(out/"observations.json")])
    except BaseException as error:
        end.update(outcome="ERROR",error=str(error))
        raise
    finally:
        atomic(out/"end.json",encoded(dict(**end,ended_at=d.stamp())))
    print(out)


if __name__=="__main__":
    if len(sys.argv)==1:run()
    else:trial(*map(Path,sys.argv[1:]))
