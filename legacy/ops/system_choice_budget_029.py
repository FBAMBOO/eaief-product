"""Replay the three original free-budget failures, ordinary controls and genuine budget refusals."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial

OUT=trial.BASE/"remediation-029/original"
PARENT=trial.BASE/"remediation-025/quality/free"
ARMS=("028","029")
SEEDS=(42,43,44)


def package(version):return trial.BASE/("release-"+version)/"candidate/EAIEF-REF.zip"


def parent_inputs():
    rows={}
    for path in sorted(PARENT.glob("worker-*.sqlite")):
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for arm,seed,raw,h in db.execute("SELECT variant,seed,raw,sha256 FROM cells WHERE task=? AND variant IN (?,?)",
                                             ("T-AC-18","D_no_compression","D_full")):
                assert sha256(raw).hexdigest()==h and (arm,seed) not in rows
                rows[arm,seed]=json.loads(raw),dict(path=path.relative_to(trial.ROOT).as_posix(),raw_sha256=h)
    assert set(rows)=={(a,s) for a in ("D_no_compression","D_full") for s in SEEDS}
    return rows


def worker(home,version):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from eaief.context import ContextService
    from native_model import LocalModel
    import eaief.context
    assert Path(eaief.context.__file__).resolve().is_relative_to(home)
    rows=parent_inputs();cases=[]
    for arm in ("D_no_compression","D_full"):
        r,_=rows[arm,42];doc=r["evidence"][0]
        value={k:doc[k] for k in ("kind","text","unit","scope","root","known","valid_from","valid_until","approved")}
        value["tenant"]="A"
        question=json.loads(r["prompt"].split("\nQuestion:\n")[-1].split("\nOptions:\n")[0])
        cases.append(dict(case="T-AC-18."+arm,arm=arm,question=question,options=list("ABC"),unit="choice",
            req=dict(tenant="A",scope=doc["scope"],epoch=4,as_of=18,required=["value"]),snap=dict(items=[value])))
    src=home/".runtime/verified"
    model=LocalModel(src,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    output=OUT/version;output.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="meter029-",ignore_cleanup_errors=True) as work:
        scratch=Path(work).resolve()
        with authority(src,trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,cases) as scope,model.server() as infer:
            scope["handler"][0]=lambda task,strategy,wire:infer(wire)
            service=ContextService(scope["catalog"],scope["gate"],scratch/"contexts.sqlite",model.tokenize,scope["resolve_credential"])
            for c in cases:
                rev=2
                budgets=(1024,960) if c["arm"]=="D_no_compression" else (1024,)
                for budget in budgets:
                    for seed in SEEDS:
                        r,source=rows[c["arm"],seed];options=r["options"];started=trial.stamp()
                        grant=dict(choice_options=options,prompt_suffix="",token_budget=budget,output_cap=2,
                            model_options=dict(seed=seed,temperature=0,grammar="root ::= [ABC]",stop=["\n"]))
                        scope["grant"](c["case"],rev,grant)
                        ref=service.prepare(c["case"],c["question"],"full")
                        packet=service.reopen(ref);assert packet["documents"]==r["evidence"]
                        before=len(scope["receiver"]);delivery=receipt=error=None
                        try:
                            delivery=service.deliver(ref);receipt=scope["receiver"][-1]
                        except ValueError as exc:
                            error=str(exc);assert error=="Context exceeds the authorized token budget"
                        sends=len(scope["receiver"])-before
                        scope["grant"](c["case"],rev+1,dict(allow=False));withdrawn=False
                        after=len(scope["receiver"])
                        try:service.deliver(ref)
                        except PermissionError:withdrawn=True
                        record=dict(version=version,task="T-AC-18",variant=c["arm"],seed=seed,budget=budget,parent=source,
                            started=started,ended=trial.stamp(),handle=ref,documents=packet["documents"],options=options,
                            grant=grant,rendering=packet.get("choice_rendering"),prompt=packet["prompt"],input_tokens=len(model.tokenize(packet["prompt"])),
                            delivery=delivery,receipt=receipt,error=error,sends=sends,withdrawal=dict(refused=withdrawn,sends=len(scope["receiver"])-after))
                        freeze(output/(f"{c['arm']}-{budget}-{seed}.json"),record)
                        rev+=2


def run():
    OUT.mkdir(parents=True,exist_ok=True);reg=OUT/"registration.json"
    freeze(reg,dict(registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else trial.stamp(),
        builds={a:trial.pin(package(a)) for a in ARMS},driver=trial.pin(Path(__file__).resolve()),
        free=trial.pin(PARENT/"protocol.json"),raw_sources=[trial.pin(p) for p in sorted(PARENT.glob("worker-*.sqlite"))],
        design="On both builds replay all three original T-AC-18/D_no_compression and three ordinary D_full keys at the original 1024. Reissue each original long case under a genuinely insufficient 960-token grant (additional control). Hold inputs, full source text, seeds, option order, grammar, two reserved output tokens and model fixed. Compare native tokens, destination receipts, refusals, and withdrawal. No model answer score is needed for the budget regression."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    for v in ARMS:
        if (OUT/v).exists() and len(list((OUT/v).glob("*.json")))==9:continue
        assert not (OUT/v).exists() or not list((OUT/v).glob("*.json"))
        with TemporaryDirectory(prefix="budget029-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=package(v);candidate_env.stage(home,"trial")
            p=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,v],cwd=home,capture_output=True)
            (OUT/(v+"-execution.log")).write_bytes(p.stdout+p.stderr);p.check_returncode()
    verify()


def verify():
    inputs=parent_inputs();rows=[];summary={};reg=OUT/"registration.json"
    for version in ARMS:
        counter=Counter()
        for p in sorted((OUT/version).glob("*.json")):
            r=json.loads(p.read_bytes());a,s=r["variant"],r["seed"];source,_=inputs[a,s]
            normal=a=="D_full";genuine=r["budget"]==960;enabled=not genuine and (version=="029" or normal)
            assert r["documents"]==source["evidence"] and r["options"]==source["options"] and r["version"]==version
            assert r["prompt"].partition("<|im_end|>")[2]==source["prompt"].partition("<|im_end|>")[2]
            assert r["withdrawal"]==dict(refused=True,sends=0) and r["sends"]==int(enabled)
            if version=="029":
                info=r["rendering"];assert info["full_tokens"]==source["submitted_tokens"]
                assert info["layout"]==("compact" if not normal and not genuine else "full")
                if normal:assert info["compact_tokens"] is None and r["prompt"]==source["prompt"]
                else:assert info["compact_tokens"]==1019
            else:assert r["prompt"]==source["prompt"]
            if enabled:
                native=r["delivery"];receipt=r["receipt"];body=receipt["body"]
                wire=json.dumps(body,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
                assert sha256(wire).hexdigest()==receipt["sha256"]==native["body_sha256"]
                assert len(body["prompt"])==native["input_tokens"]==r["input_tokens"] and len(body["prompt"])+body["n_predict"]<=r["budget"]
                assert body["seed"]==s and body["n_predict"]==2 and native["response"]["content"].strip() in list("ABC")
                if normal:
                    assert body==source["receipt"]["body"]
            else:assert r["receipt"] is None and r["delivery"] is None and r["error"]=="Context exceeds the authorized token budget"
            key="true_overflow" if genuine else "ordinary" if normal else "original_rejected"
            counter[key+"_sent"]+=int(enabled);counter[key+"_refused"]+=int(not enabled)
            rows.append(dict(version=version,kind=key,seed=s,raw=trial.pin(p),actual_input_tokens=r["input_tokens"],
                             rendering=r["rendering"],budget=r["budget"],sent=r["sends"],after_withdrawal=r["withdrawal"]["sends"]))
        assert len([r for r in rows if r["version"]==version])==9
        summary[version]=dict(counter)
    report=OUT/"budget-replay.json"
    freeze(report,dict(recalculator=trial.pin(Path(__file__).resolve()),registration=trial.pin(reg),rows=rows,summary=summary,
                       command="python -I -B -X utf8 ops/system_choice_budget_029.py verify"))
    print(json.dumps(dict(report=trial.pin(report),summary=summary)))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),sys.argv[3])
    elif sys.argv[1:2]==["verify"]:verify()
    else:run()
