"""Compare two separately registered local weights through the ordinary 024 context endpoint."""
from contextlib import ExitStack
from hashlib import file_digest, sha256
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_matrix_retest_024 as matrix
from system_dispatch import encoded, frozen_file, read, ref, stamp

f=matrix.f
OUT=matrix.ROOT/"weight-comparison-024"
PANEL=matrix.ROOT/"weight-holdout-024"
SMALL="Qwen2.5-0.5B"
LARGE="Qwen2.5-1.5B"


def method():
    OUT.mkdir(exist_ok=True)
    target=OUT/"comparison-rule.json"
    return frozen_file(target,encoded(dict(registered_at=read(ref(target))["registered_at"] if target.exists() else stamp(),
        candidate=ref(matrix.PKG),driver=ref(Path(__file__)),arms=[SMALL,LARGE],scope="Separate local trial on the identical 024 product; preserve the official 0.5B benchmark.",
        design="24 new paired blind business decisions, single authorized scoped record and exactly three options. Each arm receives the identical question, options, approved evidence and suffix. Order public IDs by seed 50317 and alternate which of two separate loopback model endpoints goes first. No retries of predictions. Limit 1 call, 1024 input plus reserved output tokens, output cap 2, seed 42 and temperature 0, grammar ABC, external model fees zero. Missing results count incorrect.",
        decision="Paired differences in correctness, stratified bootstrap with replacement across cases within each stratum, 10000 draws, seed 9246, linear 2.5/97.5 percentiles. Require positive lower bound, no stratum worse, 24 full pairs, original budget respected, and zero delivery after withdrawal. Record task latency, both token counts and model sizes. Assessment of weight effect on this panel alone.")))


def execute(home, weights):
    protected=str(PANEL.resolve()).casefold()
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and str(Path(args[0]).resolve()).casefold().startswith(protected):
            raise PermissionError("Worker cannot read the custody directory")
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    p=read(ref(OUT/"registration.json"))
    inputs=home/".runtime/verified"
    override=home/"trial-supply"
    release="E3/supply/evidence/native/release-sources.json"
    (override/release).parent.mkdir(parents=True)
    shutil.copyfile(inputs/release,override/release)
    assert sha256((override/release).read_bytes()).hexdigest()==p["runtime"]["sha256"]
    trial=override/"E2/context/evidence/prereg.json"
    trial.parent.mkdir(parents=True)
    shutil.copyfile(f.ROOT/p["new_weight_registration"]["path"],trial)
    small=LocalModel(inputs,f.TEMP/"e3q11-llama",f.MODEL)
    large=LocalModel(override,f.TEMP/"e3q11-llama",weights)
    models={SMALL:small,LARGE:large}
    assert {k:v.weights_sha256 for k,v in models.items()}==p["weights"]
    questions=json.loads((home/"public.json").read_bytes())
    if isinstance(questions,dict):questions=questions["questions"]
    assert len(questions)==len({q["id"] for q in questions})==24
    questions.sort(key=lambda q:q["id"])
    Random(50317).shuffle(questions)
    cases=[]
    for q in questions:
        key=q["id"]
        assert len(set(q["options"]))==3
        cases.append(dict(case=key,question=q["question"],kind="value",unit="choice",options=["A","B","C"],
            req=dict(tenant="A",scope=key,epoch=4,as_of=18,required=["value"]),
            snap=dict(items=[dict(kind="value",text=q["record"],unit="record",scope=key,root="snapshot/"+key,
                                  approved=True,tenant="A",known=1,valid_from=1,valid_until=40)])))
    with TemporaryDirectory(prefix="eaief-weight-pg-") as scratch, ExitStack() as stack:
        work=Path(scratch).resolve()
        env=stack.enter_context(authority(inputs,f.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,cases))
        servers={arm:stack.enter_context(model.server()) for arm,model in models.items()}
        services={arm:ContextService(env["catalog"],env["gate"],work/(arm+".sqlite"),model.tokenize,env["resolve_credential"])
                  for arm,model in models.items()}
        for index,q in enumerate(questions):
            suffix=" ".join(k+") "+v for k,v in zip("ABC",q["options"]))+" Respond with one letter."
            env["grant"](q["id"],2,dict(prompt_suffix=suffix,token_budget=1024,output_cap=2,
                model_options=dict(seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])))
            contexts={}
            for arm in ((SMALL,LARGE) if index%2==0 else (LARGE,SMALL)):
                row=dict(id=q["id"],arm=arm,stratum=q["stratum"],order=index,started_at=stamp(),received=[])
                def receive(task,strategy,body):
                    receipt=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest())
                    row["received"].append(receipt)
                    receipt["response"]=servers[arm](body)
                    return receipt["response"]
                env["handler"][0]=receive
                service=services[arm]
                try:
                    obj=service.prepare(q["id"],q["question"],"full")
                    contexts[arm]=obj
                    packet=service.reopen(obj)
                    tokens=len(models[arm].tokenize(packet["prompt"]))
                    row.update(prompt=packet["prompt"],context=obj,documents=packet["documents"],input_tokens=tokens)
                    assert q["record"] in packet["prompt"] and all(v in packet["prompt"] for v in q["options"])
                    if tokens+2<=1024:
                        before=len(env["receiver"])
                        row["delivery"]=service.deliver(obj)
                        assert len(env["receiver"])==before+1
                        row["receiver"]=env["receiver"][-1]
                    else:
                        row["budget_refused"]=True
                except (PermissionError,ValueError,KeyError) as exc:
                    row["error"]=str(exc)
                frozen_file(OUT/"predictions"/(str(index)+"-"+arm+".json"),encoded(dict(row,ended_at=stamp())))
            env["grant"](q["id"],3,dict(allow=False))
            checks={}
            for arm,ctx in contexts.items():
                before=len(env["receiver"])
                try:
                    services[arm].deliver(ctx)
                    refused=False
                except (PermissionError,ValueError):
                    refused=True
                checks[arm]=dict(refused=refused,before=before,after=len(env["receiver"]))
            frozen_file(OUT/"predictions"/(str(index)+"-withdrawal.json"),encoded(dict(id=q["id"],checks=checks)))


def run(weights, supply, expected):
    rule=method()
    supply_ref=ref(supply)
    assert expected in supply.read_text(encoding="utf-8-sig") and len(expected)==64
    with weights.open("rb") as fp:
        assert file_digest(fp,"sha256").hexdigest()==expected
    parent=read(read(ref(matrix.folder("fixed")/"result.json"))["protocol"])
    spec=frozen_file(OUT/"trial-weight-registration.json",encoded(dict(assets=dict(weights=expected),source=supply_ref,
        trial=rule,bytes=weights.stat().st_size,usage="Isolated trial-specific supply descriptor. Original signed release descriptors are retained.")))
    public=ref(PANEL/"questions.json")
    registration=frozen_file(OUT/"registration.json",encoded(dict(registered_at=stamp(),candidate=ref(matrix.PKG),method=rule,
        new_weight_registration=spec,runtime=parent["runtime_environment"],driver=ref(Path(__file__)),
        public=public,commitment=ref(PANEL/"commitment.json"),weights={SMALL:parent["model_sha256"],LARGE:expected})))
    (OUT/"predictions").mkdir()
    start=stamp()
    with TemporaryDirectory(prefix="eaief-weight-trial-") as tmp:
        home=Path(tmp).resolve()
        f.candidate_env.CANDIDATE=matrix.PKG
        f.candidate_env.stage(home,"trial")
        shutil.copyfile(PANEL/"questions.json",home/"public.json")
        proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,"worker",home,weights],cwd=home,capture_output=True)
        (OUT/"run.log").write_bytes(proc.stdout+proc.stderr)
    files=[ref(p) for p in sorted((OUT/"predictions").glob("*.json"))]
    frozen_file(OUT/"sealed-predictions.json",encoded(dict(registration=registration,candidate=ref(matrix.PKG),
        started_at=start,ended_at=stamp(),exit=proc.returncode,raw=files)))
    assert proc.returncode==0 and len(files)==72


if __name__=="__main__":
    if sys.argv[1]=="register":
        method()
    elif sys.argv[1]=="worker":
        execute(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3])
