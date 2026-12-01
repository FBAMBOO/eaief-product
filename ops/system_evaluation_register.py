"""Validate the cited numeric-register read through the distributed context API on a new fixed panel."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
import system_evaluation_q06 as study
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import build as release
import candidate_env

OUT=study.OUT.parent/"register-quantity"
SEED=7351048912
MODULE="src/eaief/context/quantity.py"


def execute(home,work):
    # Explicit request metadata supplied by a structured register client, never inferred from an answer label.
    fields=study.read(OUT/"protocol.json")["fields"]
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from eaief.context.quantity import read_register_quantity
    from context_fixture import authority
    cases=study.read(OUT/"questions.json")
    negatives=[]
    for i,kind in enumerate(("qualified","conflict","missing","wrong_unit","wrong_field")):
        row=deepcopy(cases[i])
        row["case"]="negative-"+kind
        value=next(d for d in row["snap"]["items"] if d["tenant"]=="A" and d["scope"]==row["req"]["scope"]
                   and d["kind"]=="value" and d["valid_until"]>18 and d["approved"])
        if kind=="qualified":
            value["text"]=value["text"].replace(" is "," is at most ",1)
        elif kind=="conflict":
            extra=deepcopy(value);extra["text"]=extra["text"].replace(" is "," is 999",1)
            extra["root"]+="/second";row["snap"]["items"].append(extra)
        elif kind=="missing":
            value["approved"]=False
        negatives.append(row)
    records=[];rejections=[]
    with authority(ROOT/".runtime/verified",study.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,cases+negatives) as env:
        def forbidden(*args):
            raise AssertionError("Register reads must not contact the model")
        svc=ContextService(env["catalog"],env["gate"],work/"contexts.sqlite",forbidden,env["resolve_credential"])
        for case in cases+negatives:
            kind=case["case"].removeprefix("negative-") if case["case"].startswith("negative-") else None
            for arm in ["full","lexical","reference"]:
                try:
                    bound=svc.prepare(case["case"],case["question"],arm)
                    packet=svc.reopen(bound)
                    reply=read_register_quantity(svc,bound,"inapplicable field" if kind=="wrong_field" else fields[case["family"]],
                                                 "wrong unit" if kind=="wrong_unit" else case["unit"])
                    trace=dict(case=case["case"],arm=arm,reference=bound,actual=reply,
                               candidate_inputs=packet["documents"],semantic_sha256=packet["semantic_sha256"])
                except (ValueError,PermissionError) as exc:
                    if not kind: raise
                    trace=dict(case=case["case"],arm=arm,actual=dict(state="unresolved",reason=str(exc)))
                (rejections if kind else records).append(trace)
        assert len(env["receiver"])==0
    study.save("raw.json",dict(start=study.read(OUT/"start.json")["at"],end=study.stamp(),records=records,negative=rejections,model_requests=0))


def run():
    import win32crypt
    import seal_reference_q06 as generator
    study.OUT=OUT
    OUT.mkdir(parents=True,exist_ok=True)
    dist=OUT/"candidate"
    if not dist.exists():
        release.build(dist,study.PACKAGE,[MODULE])
    packaged=dist/"EAIEF-REF.zip"
    cases,gold=generator.panel(SEED)
    qraw,araw=map(generator.pack,(cases,gold))
    assert not set(gold).intersection(study.read(OUT.parent/"q06/answers.json")) and not set(gold).intersection(study.read(OUT.parent/"q06-confirmation/answers.json"))
    protocol=OUT/"protocol.json"
    study.save("protocol.json",dict(revision="CR-F2-005",registered_at=study.read(protocol)["registered_at"] if protocol.exists() else study.stamp(),
             candidate=study.ref(packaged),parent=study.ref(study.PACKAGE),delta=study.ref(dist/"build.json"),
             driver=study.read(protocol)["driver"] if protocol.exists() else study.ref(Path(__file__).resolve()),
             generator=study.ref(Path(generator.__file__).resolve()),module=study.ref(ROOT/MODULE),input_sha256=study.sha256(qraw).hexdigest(),
             fixed_gold_sha256=study.sha256(araw).hexdigest(),seed=SEED,sample=48,strata=6,arms=["full","lexical","reference"],
             fields={f:k for f,k,_ in generator.PROFILE},environment="isolated PostgreSQL context authority, native context package, loopback-only test receiver",
             required="All 144 authorized scoped quantities and provenance exactly correct. All 15 invalid/ambiguous inputs unresolved. Zero model deliveries.",
             applicability="Explicit register grammar only; direct native cited quantity read. No model-quality or arbitrary document comprehension claim."))
    archive=OUT/"driver-at-registration.py"
    runtime=OUT/"runtime.json"
    initial=study.read(protocol)["driver"]
    driver=study.ref(Path(__file__).resolve())
    if driver!=initial: assert study.digest(archive)==initial["sha256"]
    study.save(runtime.name,dict(registered_at=study.read(runtime)["registered_at"] if runtime.exists() else study.stamp(),
        protocol=study.ref(protocol),driver=driver,original=study.ref(archive) if archive.exists() else initial,
        change="Launch the isolated native child from the workspace directory. The restricted PostgreSQL bootstrap token could not use the transient distribution as its working directory."))
    if not (OUT/"questions.json").exists(): (OUT/"questions.json").write_bytes(qraw)
    if not (OUT/"answers.sealed").exists():
        (OUT/"answers.sealed").write_bytes(win32crypt.CryptProtectData(araw,"EAIEF register gold",None,None,None,1))
    if (OUT/"result.json").exists(): return
    if not (OUT/"raw.json").exists():
        started=OUT/"start.json"
        study.save(started.name,dict(at=study.read(started)["at"] if started.exists() else study.stamp(),protocol=study.ref(protocol)))
        with TemporaryDirectory(prefix="eaief-register-") as tmp:
            work=Path(tmp).resolve()
            home=work/"distribution";home.mkdir()
            candidate_env.CANDIDATE=packaged
            candidate_env.stage(home,"trial")
            subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,home,work],cwd=ROOT,check=True)
    finish=OUT/"committed-output.json"
    study.save(finish.name,dict(at=study.read(finish)["at"] if finish.exists() else study.stamp(),raw=study.ref(OUT/"raw.json")))
    labels=win32crypt.CryptUnprotectData((OUT/"answers.sealed").read_bytes(),None,None,None,1)[1]
    assert study.sha256(labels).hexdigest()==study.read(protocol)["fixed_gold_sha256"]
    (OUT/"answers.json").write_bytes(labels)
    bycase={c["case"]:c for c in cases}
    result=study.read(OUT/"raw.json")
    marks=[]
    for r in result["records"]:
        c=bycase[r["case"]];outcome=r["actual"]
        expected=c["options"]["ABC".index(json.loads(labels)[c["case"]])]
        cited=outcome.get("witnesses",[])
        proof=all(any(w["source"]==v["source_ref"] and w["evidence"]==v["evidence_ref"] for v in r["candidate_inputs"]) for w in cited)
        marks.append(bool(outcome.get("state")=="cited" and cited and proof and outcome["value"]==str(expected) and outcome["unit"]==c["unit"]))
    refused=sum(r["actual"]["state"]=="unresolved" for r in result["negative"])
    passed=len(marks)==sum(marks)==144 and refused==len(result["negative"])==15 and result["model_requests"]==0
    study.save("result.json",dict(finished=study.stamp(),candidate=study.ref(packaged),protocol=study.ref(protocol),
              raw=study.ref(OUT/"raw.json"),opened_gold=study.ref(OUT/"answers.json"),correct=sum(marks),
              measurements=len(marks),rejections=refused,unique_cases=len(cases),model_requests=result["model_requests"],
              status="PASS" if passed else "REWORK"))
    print("Correct register quantities:",sum(marks),"/",len(marks),"; unresolved controls:",refused)


if __name__=="__main__":
    if len(sys.argv)==3:
        study.OUT=OUT
        execute(*map(Path,sys.argv[1:]))
    else:
        run()
