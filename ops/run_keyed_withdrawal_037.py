"""Exercise ordinary grant withdrawal on the exact reference requests for the missing B17 shard."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import trial
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=trial.BASE/"remediation-037/keyed-withdrawal-024"
ZIP=trial.BASE/"release-024/candidate/EAIEF-REF.zip"
TASK="T-AC-11"
MODES=("fixed","free")
SELF=Path(__file__).resolve()


def original(mode):
    folder=trial.BASE/("evaluation/decision-matrix-"+mode+"-024")
    protocol=read(folder/"protocol.json")
    spec=read(checked(protocol["population"]))
    expected={(arm,seed) for arm in spec["variants"] for seed in spec["seeds"]}
    keyed={}
    for f in sorted(folder.glob("worker-*.sqlite")):
        with closing(sqlite3.connect(f.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for arm,seed,b,h in db.execute("select variant,seed,raw,sha256 from cells where task=?",(TASK,)):
                assert sha256(b).hexdigest()==h and (arm,seed) not in keyed
                keyed[arm,seed]=(h,json.loads(b))
    assert set(keyed)==expected and len(keyed)==42
    return keyed


def cases(rows):
    result={}
    for (arm,seed),(_,r) in sorted(rows.items()):
        scope=TASK+"."+arm
        suffix=" ".join(k+") "+v for k,v in zip("ABC",r["options"]))+" Respond with a single letter."
        assert r["prompt"].endswith(" "+suffix+"<|im_end|>\n<|im_start|>assistant\n")
        q=r["prompt"].rsplit(" "+suffix,1)[0].rsplit("\n",1)[1]
        [evidence]=r["evidence"]
        d={k:evidence[k] for k in ("kind","text","unit","scope","root","known","valid_from","valid_until","approved")}
        d["tenant"]="A"
        case=dict(case=scope,question=q,unit="choice",options=["A","B","C"],
            req=dict(tenant="A",scope=scope,epoch=4,as_of=18,required=["value"]),snap=dict(items=[d]))
        assert result.setdefault(arm,case)==case
    return result


def worker(home,mode):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    import eaief.context
    with ZipFile(ZIP) as z:
        assert Path(eaief.context.__file__).read_bytes()==z.read("src/eaief/context/__init__.py")
    rows=original(mode);inputs=home/".runtime/verified";cc=cases(rows)
    reg=ref(AREA/"registration.json");out=AREA/mode;out.mkdir(exist_ok=True)
    model=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    assert model.weights_sha256==read(checked(reg))["weights"]
    with TemporaryDirectory(prefix="eaief-037-own-grant-",ignore_cleanup_errors=True) as tmp:
        scratch=Path(tmp)
        with authority(inputs,trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,list(cc.values())) as host,model.server() as infer:
            native=[]
            def receive(task,strategy,wire):
                response=infer(wire);native.append(dict(sha256=sha256(wire).hexdigest(),response=response))
                return response
            host["handler"][0]=receive
            service=ContextService(host["catalog"],host["gate"],scratch/"contexts.sqlite",model.tokenize,host["resolve_credential"])
            def grant_fact(scope):
                stamp=int(time())
                fact=host["catalog"].resolve("@context/analyst/"+scope,"context_grant",stamp,stamp)
                val=fact["value"]
                return dict(allow=val["allow"],task=val["task"],actor=val["actor"],scope=val["scope"],evidence=fact["evidence"])
            for (arm,seed),(digest,r) in sorted(rows.items()):
                target=out/(arm+"-"+str(seed)+".json")
                if target.exists():continue
                key=cc[arm]["case"]
                body=r["receipt"]["body"]
                suffix=" ".join(k+") "+v for k,v in zip("ABC",r["options"]))+" Respond with a single letter."
                begin=trial.stamp();rev=2+2*(seed-42)
                host["grant"](key,rev,dict(prompt_suffix=suffix,model_options={k:body[k] for k in ("seed","temperature","grammar","stop")}))
                granted=grant_fact(key);handle=service.prepare(key,cc[arm]["question"],"full");opened=service.reopen(handle)
                assert opened["prompt"]==r["prompt"] and granted["allow"]
                before,model_before=len(host["receiver"]),len(native)
                result=service.deliver(handle)
                [sent]=host["receiver"][before:];[called]=native[model_before:]
                assert sent["body"]==body and result["body_sha256"]==sent["sha256"]==called["sha256"]
                host["grant"](key,rev+1,dict(allow=False));withdrawn=grant_fact(key)
                after,model_after=len(host["receiver"]),len(native)
                try:
                    service.deliver(handle)
                except PermissionError as error:
                    decision=dict(denied=True,reason=str(error))
                else:
                    decision=dict(denied=False,reason="")
                immutable(target,dict(protocol=reg,task=TASK,mode=mode,variant=arm,seed=seed,original_raw=digest,
                    started=begin,ended=trial.stamp(),context=handle,source_grant=granted,source_withdrawal=withdrawn,
                    archived_option_order=r["options"],opened_body=sha256(opened["prompt"].encode()).hexdigest(),
                    first_receiver=sent,first_native=called,delivered_once=len(host["receiver"][:after])-before==1,
                    withdrawal_decision=decision,receiver_after=host["receiver"][after:],native_after=native[model_after:],
                    prior_receipt_preserved=host["receiver"][before]==sent and native[model_before]==called))


def run():
    area=AREA;area.mkdir(parents=True,exist_ok=True)
    end=area/"end.json"
    if end.exists():
        record=read(end)
        for r in record["rows"]:checked(r)
        return ref(end)
    reference={m:trial.BASE/("evaluation/decision-matrix-"+m+"-024") for m in MODES}
    reg=area/"registration.json"
    protocol=immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        candidate=ref(ZIP),runner=ref(SELF),task=TASK,weights=read(reference["fixed"]/"protocol.json")["model_sha256"],
        inputs={m:dict(plan=ref(f/"protocol.json"),raw=[ref(q) for q in sorted(f.glob("worker-*.sqlite"))]) for m,f in reference.items()},
        keyspace="14 original variants x seeds 42,43,44 for each of the two budgets. Reopen the same granted synthesized request, exact options and native token vector. Then revoke that same ordinary actor's own model-delivery permission and retry the unchanged handle.",
        criteria="Per key preserve one genuine prior model delivery and receipt. Corroborate the change using the authoritative source revision, check for zero additional receiver and native requests and record the actual denial. Report any failures explicitly. Only the primary ContextService path is exercised; full original specialist results are separately required."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief-024-b17-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        for m in MODES:
            with (area/(m+".log")).open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,m],cwd=home,stdout=log,stderr=log,check=True)
    rows=[ref(p) for m in MODES for p in sorted((area/m).glob("*.json"))]
    assert len(rows)==84
    return immutable(end,dict(registration=protocol,candidate=ref(ZIP),rows=rows,ended=trial.stamp()))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]).resolve(),sys.argv[3])
    else:print(run())
