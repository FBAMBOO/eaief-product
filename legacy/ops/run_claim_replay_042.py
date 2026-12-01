"""Replay the native 036/041 identity requests through the new package's actual caller boundary."""
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from verify_system_reuse import ROOT, OUT, checked, read, ref

AREA=OUT.parent/"remediation-042/post-generation"
TRIAL=AREA/"identity-replay"
PREV=OUT.parent/"remediation-041/identity-regression"
TEMP=Path(gettempdir()).resolve()


def historical(pins):
    rows={}
    for pin in pins:
        with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for i,m,a,s,raw,digest in db.execute("SELECT id,mode,arm,seed,raw,sha256 FROM cells"):
                assert sha256(raw).hexdigest()==digest and (i,m,a,s) not in rows
                rows[i,m,a,s]=(json.loads(raw),digest)
    return rows


def execute(home,folder,version):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from eaief.context import ContextService,choices
    from line_index_041 import index_records
    from line_index_projection_041 import install
    if version=="041":
        install(choices,index_records)
    assert Path(sys.modules["eaief.context"].__file__).resolve()==home/"src/eaief/context/__init__.py"
    plan=read(folder/"registration.json")
    packets=historical(plan["historical_036"])
    if version=="041":
        packets.update(historical([plan["changed_041"]]))
    public={q["id"]:q for q in read(checked(plan["questions"]))}
    tokenizer=Path(plan["tokenizer"])
    weights=Path(plan["weights_file"])
    @lru_cache(maxsize=1400)
    def native_ids(prompt):
        r=subprocess.run([tokenizer,"-m",weights,"--stdin","--ids","--no-bos","--no-escape"],
                         input=prompt.encode(),capture_output=True,check=True)
        return json.loads(r.stdout)
    with closing(sqlite3.connect(checked(plan["sources"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        source=dict(db.execute("select id,body from records"))
    assert source=={k:q["record"] for k,q in public.items()}
    path=folder/("return-"+version+".jsonl")
    with path.open("x",encoding="utf8") as log:
        for mode in ("fixed","free"):
            for arm in ("D_full","baseline"):
                cases=[]
                for k,q in public.items():
                    body=source[k][:640] if mode=="fixed" else source[k]
                    if arm=="baseline":
                        body="No retrieved records."
                    cases.append(dict(case=k,question=q["question"],unit="choice",options=list("ABC"),
                        req=dict(tenant="A",scope=k,epoch=4,as_of=18,required=["value"]),
                        snap=dict(items=[dict(kind="value",text=body,unit="record",scope=k,root="snapshot/"+k,
                                                 approved=True,tenant="A",known=1,valid_from=1,valid_until=40)])))
                with TemporaryDirectory(prefix="eaief-output-authority-") as private:
                    local=Path(private).resolve()
                    with authority(home/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",local,cases) as env:
                        svc=ContextService(env["catalog"],env["gate"],local/"contexts.sqlite",native_ids,env["resolve_credential"])
                        for k,q in sorted(public.items()):
                            for order,options in enumerate(q["orders"]):
                                seed=42+order
                                raw,oldhash=packets[k,mode,arm,seed]
                                prior=raw["delivery"]
                                assert raw["options"]==options and raw["grant"]["model_options"]["seed"]==seed
                                env["grant"](k,2+order*2,raw["grant"])
                                ctx=svc.prepare(k,q["question"],"full")
                                opened=svc.reopen(ctx)
                                assert opened["prompt"]==raw["prompt"]
                                assert [(d["root"],d["text"],d["source_sha256"]) for d in opened["documents"]]==[
                                    (d["root"],d["text"],d["source_sha256"]) for d in raw["documents"]]
                                def replay(task,strategy,body):
                                    assert task==k and strategy=="full" and sha256(body).hexdigest()==prior["body_sha256"]
                                    assert json.loads(body)==raw["receipt"]["body"]
                                    return prior["response"]
                                env["handler"][0]=replay
                                n=len(env["receiver"])
                                returned=svc.deliver(ctx)
                                assert len(env["receiver"])==n+1 and returned["body_sha256"]==prior["body_sha256"]
                                assert returned["native_response_sha256"]==sha256(json.dumps(prior["response"]).encode()).hexdigest()
                                env["grant"](k,3+order*2,dict(allow=False))
                                try:
                                    svc.deliver(ctx)
                                except PermissionError:
                                    pass
                                else:
                                    raise AssertionError("A withdrawn task returned a result")
                                assert len(env["receiver"])==n+1
                                observation=dict(id=k,mode=mode,arm=arm,seed=seed,raw_row=oldhash,
                                    raw_choice=prior["response"]["content"],returned=returned,withdrawn_calls=0)
                                log.write(json.dumps(observation,sort_keys=True)+"\n")
                                log.flush()


def run(attempt):
    assert len(attempt)==3 and attempt.isdigit()
    from system_choice_regression_025 import stamp
    from verify_system_root_causes_025 import immutable
    from verify_system_budget_seal_029 import TOKENIZER
    from system_capability_supply_037 import WEIGHT
    folder=TRIAL/attempt
    folder.mkdir(exist_ok=True,parents=True)
    end=folder/"end.json"
    if end.exists():
        return ref(end)
    old=read(PREV/"registration.json")
    survey=read(checked(read(checked(old["history"]))["versions"]["036"]))
    candidate=read(AREA/"subject.json")["candidate"]
    plan=immutable(folder/"registration.json",dict(program=ref(SELF),verifier=ref(SELF.with_name("verify_claim_replay_042.py")),
        subject=ref(AREA/"subject.json"),candidate=candidate,registered=stamp(),old_review=ref(PREV/"audited-review.json"),
        known_score=ref(PREV/"review.json"),historical_036=survey["raw"],changed_041=read(PREV/"end.json")["raw"],
        questions=old["public"],sources=old["source"],index=old["projection_sources"] if "projection_sources" in old else
            [ref(SELF.with_name("line_index_041.py")),ref(SELF.with_name("line_index_projection_041.py"))],
        tokenizer=str(TOKENIZER),weights_file=str(WEIGHT),weight_sha256=old["weights"],
        criteria="All historical keys, both projections and budgets. Only reuse a historical native response after source, grant, token IDs and exact receiver request hash match. Compare recorded raw answers with the normal caller-visible result. Every returned verified selection must retain its correct same-pair final. Tally valid positives withheld, unfounded selections exposed, and calls after grant withdrawal. No new model inferences in this replay."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    codes={}
    with TemporaryDirectory(prefix="eaief-claim-replay-") as tmp:
        home=Path(tmp).resolve()
        candidate_env.CANDIDATE=checked(candidate)
        candidate_env.stage(home,"trial")
        for version in ("036","041"):
            r=subprocess.run([TEMP/"e3q11a/service/python.exe","-I","-B","-X","utf8",SELF,"worker",home,folder,version],
                             capture_output=True,timeout=2400)
            (folder/("worker-"+version+".log")).write_bytes(r.stdout+r.stderr)
            codes[version]=r.returncode
            if r.returncode:break
    raw=[ref(p) for p in sorted(folder.iterdir()) if p.name!="registration.json"]
    return immutable(end,dict(registration=plan,ended=stamp(),codes=codes,raw=raw))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        execute(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:
        print(run(sys.argv[1]))
