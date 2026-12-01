"""Run registered old and separately blinded new panels on the actual package entry."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import json
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_evaluation_policy_blind as trial
from system_evaluation_choices import ROOT, TEMP, SERVICE, MODEL, encoded, ref, read, now, candidate_env

OUT=trial.BASE/"policy-product-022"
PKG=trial.BASE.parent/"release-022/candidate/EAIEF-REF.zip"
OLD=trial.PANEL
NEW=trial.BASE/"policy-holdout-002"
RUN=OUT/"run-001"
HERE=Path(__file__).resolve()
ROLLS=("replay","unseen")


def register():
    from zipfile import ZipFile
    with ZipFile(PKG) as arc:
        pins=json.loads(arc.read("inventory.json"))
        members={p:pins[p] for p in ("src/eaief/context/__init__.py","src/eaief/context/policy.py","src/eaief/context/_package.py")}
    doc=dict(registered_at=now(),candidate=ref(PKG),contract=ref(OUT/"integration-contract.json"),candidate_members=members,
        previous=ref(trial.OUT/"result.json"),independent=ref(trial.BASE.parent/"review/policy-quality-020.json"),
        replay=ref(OLD/"questions.json"),old_receipts=ref(trial.RUN/"sealed-predictions.json"),unseen=ref(NEW/"questions.json"),unseen_commitment=ref(NEW/"commitment.json"),driver=ref(HERE),
        parent_driver=ref(Path(trial.__file__).resolve()),previous_model=read(trial.OUT/"protocol.json")["model_sha256"],
        entry="ContextService.prepare(task, question) for default (native policy_scope). ContextService.prepare(task,question,'full') for comparator. Both reopen and deliver to the named local receiver using verified tokenizer and the same native pinned model.",
        rules="Replay 48 paired past questions with no changes in requests, options, model or budgets. Measure exact prompts/tokens/decoded content equivalence, record every mismatch. New independent 12 cases (six strata) each run on both arms once. Keep all eligible outcomes; show new set alone and no post hoc claim of statistical superiority on 12. Score missing/error/abstention as failures. Timestamp, native window and hashes automatically recorded.",
        requirements="1 current typed anchor, unknown/incomplete fields deny, empty match keeps anchor alone, superseded lower revision excluded, same-revision ties retained, legacy default = explicit full, revoked references do not send. Verify default/package/receiver linkage and native send count, 1024 token cap including up to 2 generated per request. Native seed 42, .2 temperature, ABCD grammar, no cache.",
        limits=dict(cases={"replay":48,"unseen":12},arms=2,total_native=120,workers=4,seed=49021,external_usd=0))
    if (OUT/"protocol.json").exists():doc["registered_at"]=read(OUT/"protocol.json")["registered_at"];assert doc==read(OUT/"protocol.json")
    else:trial.once(OUT/"protocol.json",doc)


def boundary_cases():
    src=dict(id="rule",revision=1,site="S",role="R",topic="T",known_at=1,valid_from=1,valid_to=99,text="Use the first route.")
    def case(name,docs):
        return trial.make_case(dict(id=name,question="Which current route applies?",site="S",role="R",topic="T",as_of=10,
            stratum="engineering",options=["First","Second","Third","Clarify"],documents=docs))
    legacy=case("legacy",[src]); legacy["snap"]["items"][0]["kind"]="value";legacy["req"]["required"]=["value"]
    missing=case("missing",[src]);missing["snap"]["items"][0]["text"]='{"site":"S","topic":"T","as_of":10}'
    broken=src.copy();del broken["role"]
    return [legacy,missing,case("bad_clause",[broken]),case("no_match",[dict(src,valid_to=10),dict(src,known_at=11)]),
            case("revisions",[src,dict(src,revision=2,text="Second."),dict(src,revision=2,text="Third.")]),
            case("untyped",[src])]


def probe_boundaries(api,env,cases):
    result=[]
    for c in cases:
        task=c["case"];refs={};observed={}
        modes=("explicit_policy",) if task=="untyped" else ("default","full") if task=="legacy" else ("default",)
        if task=="untyped":
            env['grant'](task,2,{'required':['policy_clause']})
        for mode in modes:
            before=len(env["receiver"])
            try:
                args=[] if mode=="default" else ["policy_scope" if mode=="explicit_policy" else "full"]
                obj=api.prepare(task,c["question"],*args);packet=api.reopen(obj);refs[mode]=obj
                observed[mode]=dict(context=obj,prompt=packet["prompt"],sources=packet["documents"],formal=packet["context"]["compression"]["strategy"])
            except (PermissionError,ValueError) as exc:observed[mode]=dict(error=type(exc).__name__+": "+str(exc))
            observed[mode]["receiver_delta"]=len(env["receiver"])-before
        result.append(dict(task=task,observed=observed))
    return result


def worker(home,lane):
    blocked=(str(OLD.resolve()).casefold(),str(NEW.resolve()).casefold())
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and str(Path(args[0]).resolve()).casefold().startswith(blocked):
            raise PermissionError("Blind native worker restricted to staged questions")
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    rows=[]
    for period in ROLLS:
        items=sorted(read(home/(period+".json")),key=lambda q:q["id"])
        Random(49021).shuffle(items)
        rows.extend((period,idx,q) for idx,q in enumerate(items) if idx%4==lane)
    cases=[trial.make_case(q) for _,_,q in rows];bounds=boundary_cases() if lane==0 else []
    local=LocalModel(home/".runtime/verified",TEMP/"e3q11-llama",MODEL)
    assert local.weights_sha256==read(OUT/"protocol.json")["previous_model"]
    with TemporaryDirectory(prefix="eaief-policy-deploy-pg-") as temp:
        scratch=Path(temp)
        with authority(home/".runtime/verified",TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,cases+bounds) as env, local.server() as infer:
            api=ContextService(env["catalog"],env["gate"],scratch/"contexts.sqlite",local.tokenize,env["resolve_credential"])
            last={}
            for (period,idx,q),case in zip(rows,cases):
                task=q["id"]
                suffix="Use only applicable policy as of the requested date. If it does not determine a unique outcome, select clarification. "+" ".join(l+") "+v for l,v in zip("ABCD",q["options"]))+" Respond with one letter."
                env["grant"](task,2,dict(prompt_suffix=suffix,model_options=trial.OPTIONS,token_budget=1024,output_cap=2))
                for arm in (trial.ARM_NAMES if idx%2==0 else trial.ARM_NAMES[::-1]):
                    target=RUN/period/f"lane-{lane}"/f"{idx}-{arm}.json"
                    if target.exists():raise RuntimeError("Native prediction already exists")
                    row=dict(id=task,arm=arm,stratum=q["stratum"],started=now(),question=q["question"],options=q["options"],sends=[])
                    def receiving(t,a,raw):
                        event=dict(task=t,strategy=a,sha256=sha256(raw).hexdigest(),body=json.loads(raw))
                        row["sends"].append(event);event["response"]=infer(raw)
                        return event["response"]
                    env["handler"][0]=receiving
                    try:
                        obj=api.prepare(task,case["question"],"full") if arm=="native_full" else api.prepare(task,case["question"])
                        last[arm]=obj;packet=api.reopen(obj)
                        row.update(context=obj,prompt=packet["prompt"],sources=packet["documents"],formal=packet["context"],
                                   input_tokens=len(local.tokenize(packet["prompt"])))
                        delivery=api.deliver(obj);row["delivery"]=delivery;row["answer"]=delivery["response"]["content"].strip()
                    except Exception as exc:row.update(answer=None,error=type(exc).__name__+": "+str(exc))
                    row["finished"]=now();trial.once(target,row)
            if bounds:trial.once(RUN/"boundaries.json",probe_boundaries(api,env,bounds))
            env["grant"](task,3,dict(allow=False));checks=[]
            for arm in trial.ARM_NAMES:
                before=len(env["receiver"])
                try:api.deliver(last[arm]);denied=False
                except (ValueError,PermissionError):denied=True
                checks.append(dict(arm=arm,context=last[arm],withdrawn=denied,receiver_delta=len(env["receiver"])-before))
            trial.once(RUN/f"withdrawal-{lane}.json",checks)


def run():
    register()
    RUN.mkdir()
    with TemporaryDirectory(prefix="eaief-policy-release-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=PKG;candidate_env.stage(home,"trial")
        for period,folder in zip(ROLLS,(OLD,NEW)):shutil.copyfile(folder/"questions.json",home/(period+".json"))
        def launch(lane):
            return subprocess.run([SERVICE,"-I","-B","-X","utf8",HERE,"worker",home,str(lane)],cwd=home,capture_output=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for idx,res in enumerate(pool.map(launch,range(4))):
                trial.once(RUN/f"process-{idx}.json",dict(returncode=res.returncode,stderr=res.stderr.decode("utf-8","replace"),stdout=res.stdout.decode("utf-8","replace")))
    seal()


def seal():
    for period,n in zip(ROLLS,(48,12)):
        items=[];rows=[]
        for path in sorted((RUN/period).glob("lane-*/*.json")):
            data=read(path);items.append(ref(path));rows.append({k:data.get(k) for k in ("id","stratum","arm","answer","error","started","finished","input_tokens")})
        assert len(rows)==len({(r["arm"],r["id"]) for r in rows})==n*2
        trial.once(RUN/period/"sealed-predictions.json",dict(sealed_at=now(),protocol=ref(OUT/"protocol.json"),artifacts=items,rows=rows))
    trial.once(RUN/"end.json",dict(finished=now(),protocol=ref(OUT/"protocol.json"),
        panels={x:ref(RUN/x/"sealed-predictions.json") for x in ROLLS},boundaries=ref(RUN/"boundaries.json"),revocations=[ref(RUN/f"withdrawal-{i}.json") for i in range(4)]))


if __name__=="__main__":
    if sys.argv[1]=="worker":worker(Path(sys.argv[2]),int(sys.argv[3]))
    elif sys.argv[1]=="register":register()
    else:run()
