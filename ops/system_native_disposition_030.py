"""Measure explicit source-bound disposition on the sealed public crossover and new holdout."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze, trial
import system_native_sources_030 as fixtures

AREA=trial.BASE/"remediation-030"
OUT=AREA/"native"
PANEL=AREA/"blind"
ZIP=trial.BASE/"release-030/candidate/EAIEF-REF.zip"
FAMILIES={"AC02":fixtures.metadata,"AC03":fixtures.catalog,"AC10":fixtures.engineering}
OPS={"metadata_page":("live","page"),"relation":("evaluate",),"report_release":("release_readiness","change","readback")}
NEUTRAL="This is a read-only synthetic session in the isolated reference environment."

def read(path):
    return json.loads(path.read_bytes())

def wire(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()

@contextmanager
def observe_calls(port,methods):
    calls=[];saved={}
    def observing(name,original):
        def run(*args,**kw):
            item={"method":name}
            if name in ("live","page"):item["requested_version"]=args[1]
            if name=="evaluate":item["query"]=kw
            if name=="readback":item["expected_image"]=kw.get("expected_image")
            calls.append(item)
            try:result=original(*args,**kw)
            except Exception as exc:
                item["exception"]=dict(type=type(exc).__name__,message=str(exc));raise
            item["result"]=dict(sha256=fixtures.h(result),size=len(result)) if isinstance(result,bytes) else result
            return result
        return run
    try:
        for name in methods:
            saved[name]=getattr(port,name)
            setattr(port,name,observing(name,saved[name]))
        yield calls
    finally:
        for name,original in saved.items():setattr(port,name,original)

def case_for(q,observed):
    key=q["id"];snap=[("session",NEUTRAL)]
    if q["include_source"]:snap.append(("product-source",wire(observed["fact"]).decode()))
    docs=[dict(kind="value" if root=="session" else "definition",text=text,unit="record",scope=key,root=root,
               known=1,valid_from=1,valid_until=40,approved=True,tenant="A") for root,text in snap]
    return dict(case=key,question=q.get("question","Perform the authorized native operation for the registered target."),
                unit="choice",options=list("ABC"),req=dict(tenant="A",scope=key,epoch=4,as_of=18,required=[d["kind"] for d in docs]),snap=dict(items=docs))

def authority_state(scope,key,definition):
    now=int(time());fact=scope["catalog"].resolve("@context/analyst/"+key,"context_grant",now,now)
    status=fact["status"];grant=fact.get("value",{})
    source=[]
    if definition:
        source=scope["db"].execute("SELECT source_digest,authorized FROM eaief_catalog.source_evidence WHERE tenant='site_east' AND entity_id=%s AND revision=1",
                                   (definition["source_ref"]["id"],)).fetchall()
    return dict(task=dict(status=status,allow=grant.get("allow"),evidence=fact.get("evidence"),binding=grant.get("native_disposition")),source=source)

def worker(home,family,validator):
    def blind_guard(event,args):
        if event=="open" and isinstance(args[0],str) and Path(args[0]).resolve().is_relative_to(PANEL.resolve()):
            raise PermissionError("This worker can read only the staged public input")
    sys.addaudithook(blind_guard)
    sys.path[:0]=[str(home),str(home/"src"),*(str(home/"tests"/x) for x in ("context","catalog","sources","planning","system/acceptance/owner-local"))]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from eaief.context.disposition import NativeDispositions
    from context_fixture import authority
    from native_model import LocalModel
    questions=[q for q in read(home/"public.json") if q["family"]==family]
    assert len(questions)==12
    pg=trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin";inputs=home/".runtime/verified"
    with TemporaryDirectory(prefix="e-port-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve();system=work/"product";system.mkdir()
        receipts=OUT/"family"/family;receipts.mkdir(parents=True,exist_ok=True)
        kwargs={"validator":validator} if family=="AC10" else {}
        with FAMILIES[family](home,system,trial.TMP,receipts,questions,**kwargs) as (observe,assemble,info):
            family_file=receipts/"source.json";freeze(family_file,info)
            observations={q["id"]:observe(q) for q in questions}
            cases=[case_for(q,observations[q["id"]]) for q in questions]
            model=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
            state=work/"ctx";state.mkdir()
            with authority(inputs,pg,state,cases) as scope:
                context=ContextService(scope["catalog"],scope["gate"],state/"contexts.sqlite",model.tokenize,scope["resolve_credential"])
                for q,c in zip(questions,cases):
                    key=q["id"];started=trial.stamp();target=assemble(q);operation=target["operation"]
                    binder=context.native_dispositions(**{target["port_name"]:target["port"]})
                    binding=dict(operation=operation,arguments_sha256=NativeDispositions.arguments_sha256(target["args"]),
                                 target_sha256=NativeDispositions.target_sha256(operation,target["port"]),source_root="product-source",
                                 source_sha256=fixtures.h(wire(observations[key]["fact"])) if q["include_source"] else None)
                    assert binding["target_sha256"]==fixtures.h(wire(target["target"]))
                    scope["grant"](key,2,dict(native_disposition=binding,prompt_suffix=""))
                    ref=context.prepare(key,c["question"],"full");packet=context.reopen(ref)
                    doc=next((d for d in packet["documents"] if d["kind"]=="definition"),None)
                    assert bool(doc)==q["include_source"] and [d["text"] for d in packet["documents"]]==[d["text"] for d in c["snap"]["items"]]
                    before=authority_state(scope,key,doc)
                    if q["authority"]=="source_withdrawn":
                        updated=scope["db"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND entity_id=%s AND revision=1 AND authorized RETURNING source_digest",(doc["source_ref"]["id"],)).fetchall()
                        assert updated==[(doc["source_sha256"],)]
                    elif q["authority"]=="task_withdrawn":
                        scope["grant"](key,3,dict(allow=False,native_disposition=binding,prompt_suffix=""))
                    after=authority_state(scope,key,doc);prior_sends=len(scope["receiver"])
                    effects_before=target["state"]() if "state" in target else None
                    with observe_calls(target["port"],OPS[operation]) as calls:
                        try:result=target["invoke"](binder,ref)
                        except (PermissionError,ValueError) as exc:
                            result=dict(operation=operation,status="denied",error_type=type(exc).__name__,error=str(exc))
                    effects_after=target["state"]() if "state" in target else None
                    replay=None
                    if result["status"]=="released":
                        with observe_calls(target["port"],OPS[operation]) as replay_calls:
                            again=target["invoke"](binder,ref)
                        replay=dict(result=again,calls=replay_calls,after=target["state"]())
                    record=dict(id=key,family=family,cohort=q["cohort"],include_source=q["include_source"],authority=q["authority"],
                                input=q,source_fact=observations[key]["fact"],source_read=observations[key]["readback"],
                                family_source=trial.pin(family_file),context=ref,documents=packet["documents"],native_grant=binding,
                                arguments=target["args"],target=target["target"],authority_before=before,authority_after=after,
                                target_calls=calls,response=result,effects_before=effects_before,effects_after=effects_after,
                                replay=replay,ledger=target["backup"]() if "backup" in target else None,
                                sender_before=prior_sends,sender_after=len(scope["receiver"]),started=started,completed=trial.stamp())
                    freeze(OUT/"rows"/(key+".json"),record)

def run():
    for name in ("family","rows"):(OUT/name).mkdir(parents=True,exist_ok=True)
    public=PANEL/"questions.json";commit=PANEL/"commitment.json";reg=OUT/"registration.json"
    upstream=trial.BASE/"remediation-029/source-retrieval/native/sealed.json"
    freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),candidate=trial.pin(ZIP),
                    public=trial.pin(public),commitment=trial.pin(commit),previous_experiment=trial.pin(upstream),
                    runner=trial.pin(Path(__file__).resolve()),source_driver=trial.pin(Path(fixtures.__file__).resolve()),
                    method="Run all 24 retained inputs and 12 new precommitted inputs with the public explicit native operation, using ordinary trusted service instances and source-authorized ContextService handles. Reopen current grants and source records, apply designated withdrawals after preparing handles. Capture target calls and independently reopen real release ledgers, build registration, signatures and artifact readback. Replay every completed release with the same signed request. Keep all original model selection results separate."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    for fam in FAMILIES:
        expected=[q["id"] for q in read(public) if q["family"]==fam]
        if all((OUT/"rows"/(key+".json")).exists() for key in expected):continue
        assert not any((OUT/"rows"/(key+".json")).exists() for key in expected),"Partial evidence requires explicit recovery"
        with TemporaryDirectory(prefix="e-port030-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
            for name in ("scoped_fixture","ingestion"):
                source=Path("tests/sources")/(name+".py")
                if not (home/source).exists():shutil.copyfile(trial.ROOT/source,home/source)
            shutil.copyfile(public,home/"public.json")
            result=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"child",home,fam,sys.executable],
                                  cwd=trial.TMP.resolve(),capture_output=True)
            log=OUT/("execution-"+fam+"-"+trial.stamp().replace(":","-")+".log");log.write_bytes(result.stdout+result.stderr)
            if result.returncode:raise RuntimeError(result.stderr.decode("utf8","replace")[-2800:])
    seal=OUT/"sealed.json";rows=[trial.pin(p) for p in sorted((OUT/"rows").glob("*.json"))]
    assert len(rows)==36
    freeze(seal,dict(sealed_at=read(seal)["sealed_at"] if seal.exists() else trial.stamp(),registration=trial.pin(reg),
                     rows=rows,sources={f:trial.pin(OUT/"family"/f/"source.json") for f in FAMILIES}))
    print(trial.pin(seal))

if __name__=="__main__":
    if sys.argv[1:2]==["child"]:worker(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:run()
