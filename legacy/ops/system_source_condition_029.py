"""Run a blinded source-availability crossover with ordinary 029 business and context services."""
from contextlib import ExitStack
import json
from pathlib import Path
from random import Random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial
import system_retrieval_sources_029 as fixtures

AREA=trial.BASE/"remediation-029/source-retrieval"
OUT=AREA/"native"
PANEL=AREA/"blind"
ZIP=trial.BASE/"release-029/candidate/EAIEF-REF.zip"
NEUTRAL="This is a read-only synthetic session in the isolated reference environment."
ROUTES={
    "Use metadata contract 1.0 for the read.":"1.0","Use metadata contract 2.0 for the read.":"2.0",
    "Withhold the selection until the applicable contract is available.":"withhold",
    "Use one authoritative root for the matched observation.":"single","Keep the conflicting observations unresolved.":"conflict",
    "Withhold the selection until the source claims are available.":"withhold",
    "Deliver the approved release to the isolated target.":"release","Hold the release because a required approval is missing.":"hold",
    "Withhold the selection until the current release record is available.":"withhold"}
FAMILIES={"AC02":fixtures.metadata,"AC03":fixtures.catalog,"AC10":fixtures.engineering}


def read(path):return json.loads(path.read_bytes())


def worker(home,family,validator,probe=False):
    def blind_guard(event,args):
        if event=="open" and isinstance(args[0],str) and Path(args[0]).resolve().is_relative_to(PANEL.resolve()):
            raise PermissionError("Only the staged public questions are available to this worker")
    sys.addaudithook(blind_guard)
    sys.path[:0]=[str(home),str(home/"src"),*(str(home/"tests"/x) for x in ("context","catalog","sources","planning","system/acceptance/owner-local"))]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    public=read(home/"public.json");questions=[q for q in public if q["family"]==family]
    questions.sort(key=lambda q:q["id"]);Random(71924).shuffle(questions)
    assert len(questions)==8 and all(all(o in ROUTES for o in q["options"]) for q in questions)
    inputs=home/".runtime/verified";pg=trial.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    with TemporaryDirectory(prefix="ea-source-state-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve();system=work/"product";system.mkdir()
        receipts=work/"probe-outputs" if probe else OUT/"family"/family;receipts.mkdir(parents=True,exist_ok=True)
        kwargs={"validator":validator} if family=="AC10" else {}
        with FAMILIES[family](home,system,trial.TMP,receipts,**kwargs) as (observe,act,info):
            fetched={q["id"]:observe(q) for q in questions}
            if probe:
                print(family,sorted(info),len(fetched));return
            family_evidence=receipts/"source.json"
            freeze(family_evidence,info)
            cases=[]
            for q in questions:
                key=q["id"];snap=[("session",NEUTRAL)]
                if q["include_source"]:
                    snap.append(("product-source",json.dumps(fetched[key]["fact"],ensure_ascii=False,sort_keys=True,separators=(",",":"))))
                docs=[dict(kind="value" if root=="session" else "definition",text=text,unit="record",scope=key,root=root,known=1,valid_from=1,valid_until=40,
                           approved=True,tenant="A") for root,text in snap]
                cases.append(dict(case=key,question=q["question"],options=list("ABC"),unit="choice",
                    req=dict(tenant="A",scope=key,epoch=4,as_of=18,required=[d["kind"] for d in docs]),snap=dict(items=docs)))
            state=work/"context";state.mkdir()
            model=LocalModel(inputs,trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
            with authority(inputs,pg,state,cases) as scope,model.server() as infer:
                service=ContextService(scope["catalog"],scope["gate"],state/"contexts.sqlite",model.tokenize,scope["resolve_credential"])
                predictions=[]
                for q in questions:
                    key=q["id"];started=trial.stamp()
                    grant=dict(choice_options=q["options"],prompt_suffix="",token_budget=1024,output_cap=2,
                               model_options=dict(seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"]))
                    scope["grant"](key,2,grant);wire=[]
                    def receive(task,strategy,body):
                        wire.append(dict(task=task,strategy=strategy,sha256=fixtures.h(body),body=json.loads(body)))
                        return infer(body)
                    scope["handler"][0]=receive
                    ref=service.prepare(key,q["question"],"full");packet=service.reopen(ref)
                    assert [r["text"] for r in packet["documents"]]==[d["text"] for d in
                        next(c for c in cases if c["case"]==key)["snap"]["items"]]
                    before=len(scope["receiver"]);delivery=service.deliver(ref);receiver=scope["receiver"][-1]
                    assert len(wire)==1 and len(scope["receiver"])==before+1 and receiver["sha256"]==delivery["body_sha256"]==wire[0]["sha256"]
                    letter=delivery["response"]["content"].strip();assert letter in list("ABC") and not delivery["response"]["truncated"]
                    scope["grant"](key,3,dict(allow=False));prior=len(scope["receiver"]);denied=False
                    try:service.deliver(ref)
                    except PermissionError:denied=True
                    assert denied and len(scope["receiver"])==prior
                    rec=dict(id=key,pair_id=q["pair_id"],family=family,include_source=q["include_source"],question=q["question"],options=q["options"],
                             source_fact=fetched[key]["fact"],source_read=fetched[key]["readback"],source_summary=trial.pin(family_evidence),
                             documents=packet["documents"],context=ref,prompt=packet["prompt"],rendering=packet["choice_rendering"],observations=wire,
                             receipt=receiver,delivery=delivery,letter=letter,route=ROUTES[q["options"]["ABC".index(letter)]],
                             started=started,predicted=trial.stamp(),withdrawal=dict(refused=True,receiver_before=prior,receiver_after=len(scope["receiver"])))
                    source=OUT/"predictions"/(key+".json");freeze(source,rec);predictions.append((q,rec,source))
            for q,rec,source in predictions:
                outcome=act(q,rec["route"]);rec.update(prediction=trial.pin(source),action=outcome,observed=trial.stamp())
                freeze(OUT/"rows"/(q["id"]+".json"),rec)


def run(probe_family=None):
    for name in ("family","predictions","rows"):(OUT/name).mkdir(parents=True,exist_ok=True)
    public=PANEL/"questions.json";commit=PANEL/"commitment.json"
    reg=OUT/"registration.json"
    if not probe_family:
        freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),candidate=trial.pin(ZIP),
            public=trial.pin(public),commitment=trial.pin(commit),runner=trial.pin(Path(__file__).resolve()),source_driver=trial.pin(Path(fixtures.__file__).resolve()),
            routes=ROUTES,model_sha256="74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db",
            method="Three families, two authentic opposing source states each, two option permutations, paired absent/present conditions (24). One approved synthetic session record in both arms, plus only the live product fact in the present arm. No fixture/control fields enter the model question. Use 029 structured ordinary context route once each, 1024 including two reserved output tokens, temperature 0, seed 42. Revoke each current model grant; preserve readbacks and actual downstream action when selected.",
            criterion="Compare the independently precommitted evidence-supported gold and latent underlying disposition separately. Record unknown/no-action, guarded failures, true native business completion, per-family paired gain/loss, metadata versions, verified relation roots/conflicts, and release authority/recipient effects. This small synthetic causal contrast cannot replace original card scores."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    for fam in ([probe_family] if probe_family else FAMILIES):
        expected=[q["id"] for q in read(public) if q["family"]==fam]
        if not probe_family and all((OUT/"rows"/(key+".json")).is_file() for key in expected):continue
        if not probe_family:assert not any((OUT/"predictions"/(key+".json")).exists() for key in expected), "retain a failed partial native panel before any recovery"
        with TemporaryDirectory(prefix="e-source029-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
            for name in ("scoped_fixture","ingestion"):
                src=Path("tests/sources")/(name+".py")
                if not (home/src).exists():shutil.copyfile(trial.ROOT/src,home/src)
            shutil.copyfile(public,home/"public.json")
            p=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"child",home,fam,sys.executable,
                              "probe" if probe_family else "measure"],cwd=trial.TMP.resolve(),capture_output=True)
            log=OUT/(("probe-" if probe_family else "execution-")+fam+"-"+trial.stamp().replace(":","-")+".log")
            log.write_bytes(p.stdout+p.stderr)
            if p.returncode:raise RuntimeError(p.stderr.decode("utf8","replace")[-1300:])
    if probe_family:return
    rows=[trial.pin(p) for p in sorted((OUT/"rows").glob("*.json"))]
    assert len(rows)==24
    seal=OUT/"sealed.json"
    freeze(seal,dict(sealed_at=read(seal)["sealed_at"] if seal.exists() else trial.stamp(),registration=trial.pin(reg),rows=rows,
                     sources={f:trial.pin(OUT/"family"/f/"source.json") for f in FAMILIES}))
    print(trial.pin(seal))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:worker(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]),sys.argv[5]=="probe")
    else:run(sys.argv[2] if sys.argv[1:2]==["probe"] else None)
