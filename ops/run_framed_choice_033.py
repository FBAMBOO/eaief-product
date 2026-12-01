"""Replay the frame candidate via its ordinary context service with original grants and withdrawal."""
from collections import Counter
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import trial,freeze

AREA=trial.BASE/"remediation-033/framed-literal-development"
DEST=AREA/"native"
ZIP=AREA/"candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()


def read(path):return json.loads(path.read_bytes())


def register():
    import study_framed_choice_033 as study
    c=study.census;capacity=read(AREA/"capacity.json");lookup={(r["group"],*r["key"]):r for r in capacity["rows"]}
    material=[]
    for group,key,h,question,docs,options,available,actual,receipt in c.inputs():
        if group.startswith("original_"):continue
        control=lookup[group,*key];[doc]=docs
        seed=key[1] if group.startswith("blind_") else key[2] if group in ("budget_ordinary","budget_long","budget_960") else 42
        material.append(dict(group=group,key=key,origin=h,question=question,record={k:doc[k] for k in c.FIELDS},
            options=options,available=available,seed=seed,expected_route=control["new_route"]))
    with ZipFile(ZIP) as archive:
        scope={};exec(compile(archive.read(study.EXTRA),study.EXTRA,"exec"),scope)
        original={}
        with ZipFile(c.ARCHIVE) as base:exec(compile(base.read(study.PRODUCT),study.PRODUCT,"exec"),original)
    for q in read(AREA/"new-control.json"):
        key=q["id"];doc=dict(kind="value",text=q["text"],unit="record",scope=key,root="snapshot/"+key,valid_from=1,valid_until=40,known=1)
        args=(q["question"],[c.wire(doc).decode()],q["options"])
        frame=scope["framed_prompt"](*args);n=c.measure((key,frame,"literal"))[2]
        six=[c.measure((key,original["choice_prompt"](*args,**config),"literal"))[2] for _,config in c.LAYOUTS]
        if key=="new-single-line":
            assert n<=1022
            available=n;route=next((name for (name,_),length in zip(c.LAYOUTS,six) if length<=n),"framed")
        else:
            assert min(n,*six)>1022
            available=1022;route=None
        material.append(dict(group="new",key=[key],origin=None,question=q["question"],record=doc,options=q["options"],
                             available=available,seed=42,expected_route=route))
    assert len(material)==41
    DEST.mkdir(parents=True,exist_ok=True);freeze(DEST/"public.json",material)
    reg=DEST/"registration.json";freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),study=trial.pin(AREA/"registration.json"),
        public=trial.pin(DEST/"public.json"),candidate=trial.pin(ZIP),capacity=trial.pin(AREA/"capacity.json"),driver=trial.pin(SELF),
        scope="Actual original authorizations for 21 budget keys and 18 blind-boundary keys plus new single-line and genuine-overflow cases. Enforce 2-token output cap, no unauthorized source changes, include real receipt or zero native/receiver sends and withdrawal for each key."))


def worker(home):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    reg=read(DEST/"registration.json");assert reg["candidate"]==trial.pin(ZIP)
    with ZipFile(ZIP) as archive:
        for member in ("src/eaief/context/choices.py","src/eaief/context/framed_choice.py","tests/context/native_model.py"):
            assert (home/member).read_bytes()==archive.read(member)
    material=read(DEST/"public.json");cases={}
    for q in material:
        d=dict(q["record"],approved=True,tenant="A");name=d["scope"]
        entry=dict(case=name,question=q["question"],unit="choice",options=list("ABC"),req=dict(tenant="A",scope=name,
            epoch=4,as_of=18,required=[d["kind"]]),snap=dict(items=[d]))
        assert cases.setdefault(name,entry)==entry
    inputs=home/".runtime/verified";engine=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    output=[];seq=Counter();native=[]
    with TemporaryDirectory(prefix="frame-pg-") as tmp,engine.server(profile="choice-1024-2") as infer:
        scratch=Path(tmp)
        with authority(inputs,trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,list(cases.values())) as env:
            def send(task,strategy,payload):
                native.append(dict(task=task,sha256=trial.sha256(payload).hexdigest()))
                return infer(payload)
            env["handler"][0]=send
            service=ContextService(env["catalog"],env["gate"],scratch/"contexts.sqlite",engine.tokenize,env["resolve_credential"])
            def observe(ctx):
                before=len(env["receiver"]);nn=len(native);result={}
                try:result["delivery"]=service.deliver(ctx)
                except (PermissionError,ValueError) as exc:result.update(error_type=type(exc).__name__,error=str(exc))
                return dict(result,receiver=env["receiver"][before:],native=native[nn:])
            for q in material:
                name=q["record"]["scope"];revision=2+2*seq[name];seq[name]+=1;started=trial.stamp()
                grant=dict(choice_options=q["options"],prompt_suffix="",token_budget=q["available"]+2,output_cap=2,
                           model_options=dict(seed=q["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"]))
                env["grant"](name,revision,grant)
                handle=service.prepare(name,q["question"],"full");packet=service.reopen(handle)
                [doc]=packet["documents"];assert all(doc[k]==v for k,v in q["record"].items())
                result=observe(handle);env["grant"](name,revision+1,dict(allow=False));withdrawn=observe(handle)
                output.append(dict(group=q["group"],key=q["key"],grant=grant,prompt=packet["prompt"],rendering=packet["choice_rendering"],
                    documents=packet["documents"],input_tokens=len(engine.tokenize(packet["prompt"])),initial=result,withdrawn=withdrawn,
                    started=started,finished=trial.stamp()))
    freeze(DEST/"observations.json",dict(candidate=trial.pin(ZIP),weights=engine.weights_sha256,observations=output))


def run():
    register();reg=DEST/"registration.json";end=DEST/"end.json"
    if not end.exists():
        from system_evaluation_choices import candidate_env
        with TemporaryDirectory(prefix="frame-test-",ignore_cleanup_errors=True) as temp:
            home=Path(temp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
            with (DEST/"worker.log").open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home],cwd=home,stdout=log,stderr=log,check=True)
        freeze(end,dict(registration=trial.pin(reg),finished=trial.stamp(),raw=trial.pin(DEST/"observations.json")))
    return trial.pin(end)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]))
    else:print(run())
