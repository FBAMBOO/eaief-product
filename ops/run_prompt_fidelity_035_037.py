"""Replay unchanged original business requests on the 035 legacy and structured choice interfaces."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_keyed_withdrawal_037 as historical
from run_keyed_withdrawal_037 import TASK,MODES,trial
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
AREA=trial.BASE/"remediation-037/node-work/prompt-fidelity-035"
ZIP=trial.BASE/"release-035/candidate/EAIEF-REF.zip"
ROUTES=("legacy_suffix","structured_choice")


def worker(home,mode):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    import eaief.context
    import native_model
    from eaief.context import choices
    inputs=home/".runtime/verified"
    with ZipFile(ZIP) as z:
        for module,member in ((eaief.context,"src/eaief/context/__init__.py"),(choices,"src/eaief/context/choices.py"),(native_model,"tests/context/native_model.py")):
            assert Path(module.__file__).read_bytes()==z.read(member)
    rows=historical.original(mode)
    cases=historical.cases(rows)
    reg=ref(AREA/"registration.json")
    out=AREA/mode
    out.mkdir(exist_ok=True)
    model=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    assert model.weights_sha256==read(checked(reg))["weights"]
    with TemporaryDirectory(prefix="eaief-035-native-fidelity-",ignore_cleanup_errors=True) as tmp:
        temp=Path(tmp)
        with authority(inputs,trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",temp,list(cases.values())) as host,model.server() as native:
            responses=[]
            def receive(task,strategy,body):
                data=native(body)
                responses.append(dict(wire_sha256=sha256(body).hexdigest(),response=data))
                return data
            host["handler"][0]=receive
            service=ContextService(host["catalog"],host["gate"],temp/"product.sqlite",model.tokenize,host["resolve_credential"])
            for (arm,seed),(digest,original) in sorted(rows.items()):
                old=ref(historical.AREA/mode/(arm+"-"+str(seed)+".json"))
                old_row=read(checked(old))
                assert old_row["original_raw"]==digest and old_row["archived_option_order"]==original["options"]
                key=cases[arm]["case"]
                knobs={k:original["receipt"]["body"][k] for k in ("seed","temperature","grammar","stop")}
                for route_index,route in enumerate(ROUTES):
                    dest=out/(arm+"-"+str(seed)+"-"+route+".json")
                    if dest.exists():
                        continue
                    start=trial.stamp()
                    rev=2+4*(seed-42)+2*route_index
                    if route=="legacy_suffix":
                        opts=dict(prompt_suffix=" ".join(k+") "+v for k,v in zip("ABC",original["options"]))+" Respond with a single letter.")
                    else:
                        opts=dict(choice_options=original["options"],prompt_suffix="")
                    host["grant"](key,rev,dict(opts,model_options=knobs))
                    def source():
                        stamp=int(time())
                        fact=host["catalog"].resolve("@context/analyst/"+key,"context_grant",stamp,stamp)
                        g=fact["value"]
                        return dict(version=fact["evidence"]["version"],assertion=fact["evidence"],
                            value={k:g[k] for k in ("actor","task","scope","allow","token_budget","output_cap","question","epoch")})
                    grant=source()
                    handle=service.prepare(key,cases[arm]["question"],"full")
                    opened=service.reopen(handle)
                    first=len(host["receiver"])
                    first_model=len(responses)
                    delivered=service.deliver(handle)
                    [actual]=host["receiver"][first:]
                    [model_row]=responses[first_model:]
                    assert actual["sha256"]==delivered["body_sha256"]==model_row["wire_sha256"]
                    host["grant"](key,rev+1,dict(allow=False))
                    revoked=source()
                    try:
                        service.deliver(handle)
                    except PermissionError as err:
                        denial=str(err)
                    else:
                        denial=None
                    immutable(dest,dict(protocol=reg,task=TASK,mode=mode,variant=arm,seed=seed,route=route,
                        started=start,ended=trial.stamp(),original_raw=digest,original_withdrawal=old,
                        controls=knobs,options=original["options"],authorized_request=opts,grant=grant,revoked=revoked,
                        prepared=opened["prompt"],rendering=opened.get("choice_rendering"),receiver=actual,native=model_row,
                        denial=denial,extra_receiver=len(host["receiver"])-first-1,extra_native=len(responses)-first_model-1))


def run():
    AREA.mkdir(parents=True,exist_ok=True)
    end=AREA/"end.json"
    if end.exists():
        result=read(end)
        for p in result["raw"]:
            checked(p)
        return ref(end)
    old=ref(historical.AREA/"independent-review.json")
    base=read(checked(old))
    oldplan=read(checked(base["registration"]))
    plan=AREA/"registration.json"
    reg=immutable(plan,dict(registered_at=read(plan)["registered_at"] if plan.exists() else trial.stamp(),candidate=ref(ZIP),
        driver=ref(SELF),original_reader=ref(Path(historical.__file__).resolve()),weights=oldplan["weights"],prior_review=old,
        original_protocol=base["registration"],dataset=read(checked(oldplan["inputs"]["fixed"]["plan"]))["synthetic_sources"],
        rule="84 original T-AC-11 keys, immutable question, evidence, options/order, sampling controls and policy limits on both 035 interfaces. One native 0.5B delivery per interface, then ordinary same-actor withdrawal. Independently compare full prepared UTF-8 with the genuine native prompt, preserve historical mismatches. No answer, gold or choice result is used in preparing, gating, routing, or grading fidelity."))
    start=trial.stamp()
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    with TemporaryDirectory(prefix="eaief-035-native-fidelity-package-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve()
        candidate_env.CANDIDATE=ZIP
        candidate_env.stage(home,"trial")
        for mode in MODES:
            with (AREA/(mode+".log")).open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,mode],cwd=home,stdout=log,stderr=log,check=True,timeout=900)
    entries=[ref(p) for mode in MODES for p in sorted((AREA/mode).glob("*.json"))]
    assert len(entries)==168
    return immutable(end,dict(registration=reg,candidate=ref(ZIP),started_at=start,ended_at=trial.stamp(),raw=entries))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else:
        print(run())
