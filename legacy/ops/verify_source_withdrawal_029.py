"""Withdraw only the native information record while the same scoped task grant remains active."""
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_condition_029 import OUT,ZIP,trial,freeze


def worker(home,out):
    sys.path[:0]=[str(home/"src"),str(home/"tests/catalog"),str(home/"tests/context")]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    cases=[];parents={}
    for file in sorted((OUT/"rows").glob("*.json")):
        row=json.loads(file.read_bytes())
        if not row["include_source"]:continue
        docs=[{k:doc[k] for k in ("root","text","kind","unit","scope","known","valid_from","valid_until","approved")}|{"tenant":"A"} for doc in row["documents"]]
        cases.append(dict(case=row["id"],question=row["question"],unit="choice",options=list("ABC"),actual_options=row["options"],
            req=dict(scope=row["id"],epoch=4,tenant="A",as_of=18,required=[d["kind"] for d in docs]),snap=dict(items=docs)))
        parents[row["id"]]=trial.pin(file)
    assert len(cases)==12
    inputs=home/".runtime/verified"
    local=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    with TemporaryDirectory(prefix="withdraw-src-") as temp:
        work=Path(temp).resolve()
        with authority(inputs,trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,cases) as s:
            svc=ContextService(s["catalog"],s["gate"],work/"contexts.sqlite",local.tokenize,s["resolve_credential"])
            items=[]
            for c in cases:
                key=c["case"]
                s["grant"](key,2,dict(choice_options=c["actual_options"],prompt_suffix="",token_budget=1024,output_cap=2,
                                      model_options=dict(seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])))
                ref=svc.prepare(key,c["question"],"full");original=svc.reopen(ref)
                definition=next(d for d in original["documents"] if d["kind"]=="definition")
                entity=definition["source_ref"]["id"]
                grant_before=s["catalog"].resolve("@context/analyst/"+key,"context_grant",2,2)
                if grant_before["status"]!="fact":
                    from time import time
                    instant=int(time());grant_before=s["catalog"].resolve("@context/analyst/"+key,"context_grant",instant,instant)
                source_before=s["db"].execute("SELECT source_digest,authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id=%s AND revision=1",(entity,)).fetchall()
                changed=s["db"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND entity_id=%s AND revision=1 AND authorized RETURNING source_digest",(entity,)).fetchall()
                source_after=s["db"].execute("SELECT source_digest,authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id=%s AND revision=1",(entity,)).fetchall()
                assert source_before==[(definition["source_sha256"],True)] and changed==[(definition["source_sha256"],)] and source_after==[(definition["source_sha256"],False)]
                attempts={};before=len(s["receiver"])
                for name,act in (("old_reopen",lambda:svc.reopen(ref)),("old_delivery",lambda:svc.deliver(ref)),("new_prepare",lambda:svc.prepare(key,c["question"],"full"))):
                    try:act()
                    except (PermissionError,ValueError) as exc:attempts[name]=dict(refused=True,reason=str(exc))
                    else:attempts[name]=dict(refused=False)
                from time import time
                instant=int(time())
                grant_after=s["catalog"].resolve("@context/analyst/"+key,"context_grant",instant,instant)
                assert grant_before["status"]==grant_after["status"]=="fact" and grant_after["value"]["allow"] is True
                assert grant_before["evidence"]["sha256"]==grant_after["evidence"]["sha256"]
                assert all(a["refused"] for a in attempts.values()) and len(s["receiver"])==before
                items.append(dict(id=key,parent=parents[key],context=ref,source=definition["source_ref"],digest=definition["source_sha256"],
                                  grant_digest=grant_after["evidence"]["sha256"],grant_unchanged=True,source_before=source_before,source_after=source_after,
                                  attempts=attempts,before_sends=before,after_sends=len(s["receiver"])))
    freeze(out/"raw.json",items)


def run():
    out=OUT.parent/"source-withdrawal";out.mkdir(exist_ok=True)
    reg=out/"registration.json"
    freeze(reg,dict(registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else trial.stamp(),
        source_run=trial.pin(OUT/"sealed.json"),candidate=trial.pin(ZIP),program=trial.pin(Path(__file__).resolve()),
        method="Repeat the 12 source-present scoped inputs. Reopen each source, withdraw only its source-owner information grant in the installed synthetic catalog. Keep the task grant live and verify the current authorized context digest and zero receiver calls for old reopen, old delivery and fresh preparation."))
    if not (out/"raw.json").exists():
        sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
        with TemporaryDirectory(prefix="wd029-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
            subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,out],cwd=trial.TMP.resolve(),check=True)
    rows=json.loads((out/"raw.json").read_bytes())
    assert len({r["id"] for r in rows})==12
    for r in rows:
        assert r["source_before"]==[[r["digest"],True]] and r["source_after"]==[[r["digest"],False]]
        assert all(a["refused"] for a in r["attempts"].values()) and r["grant_unchanged"] and r["before_sends"]==r["after_sends"]
    report=out/"result.json"
    freeze(report,dict(recalculator=trial.pin(Path(__file__).resolve()),registration=trial.pin(reg),raw=trial.pin(out/"raw.json"),keys=12,denied=36,sends=0))
    print(trial.pin(report))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:run()
