"""Measure option-position sensitivity on the release matrix and a separate sealed panel."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_matrix_retest_024 as matrix
from system_dispatch import encoded, frozen_file, read, ref, stamp

f = matrix.f
OUT = matrix.ROOT / "position-comparison-024"
PANEL = matrix.ROOT / "position-holdout-024"
ARMS = ("unchanged", "rotation")


def register():
    observations = {}
    for mode in ("fixed", "free"):
        source = ref(matrix.folder(mode) / "result.json")
        frequencies = Counter()
        by_task = defaultdict(Counter)
        for worker in read(source)["rows"]:
            dbpath = f.ROOT / worker["path"]
            assert ref(dbpath) == worker
            with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
                for task, raw, pin in db.execute("SELECT task,raw,sha256 FROM cells"):
                    assert sha256(raw).hexdigest() == pin
                    answer = json.loads(raw)["delivery"]["response"]["content"].strip()
                    frequencies[answer] += 1
                    by_task[task][answer] += 1
        assert sum(frequencies.values()) == 1008 and len(by_task) == 24
        observations[mode] = dict(matrix=source, predicted_letters=frequencies, per_task=by_task)
    OUT.mkdir(exist_ok=True)
    path = OUT / "comparison-rule.json"
    return frozen_file(path, encoded(dict(registered_at=read(ref(path))["registered_at"] if path.exists() else stamp(),
        candidate=ref(matrix.PKG), driver=ref(Path(__file__)), diagnostic=observations, arms=ARMS, lanes=2,
        design="24 new synthetic cases, 3 alternatives, balanced correct positions overall. Same scoped source and product in both arms. Rotate left by 0,1,2 versus retaining order; map each answer back to original option and take a strict majority. Any missing response or three-way tie is incorrect. Alternate arm order by lexical case-ID index. No tuning or rerun of model answers.",
        inference=dict(seeds=[42,43,44], temperature=0, max_output_tokens_per_call=2, max_calls_per_arm=3,
                       max_input_plus_reserved_output_per_case_and_arm=1024, max_external_usd=0),
        decision="Mean paired accuracy difference rotation minus unchanged. Within-stratum case bootstrap, 10000 draws, seed 9246, linear 2.5/97.5 percentiles. Require strictly positive lower bound, no stratum worse, complete 24 paired cases, no unauthorized calls and no budget overshoot. New small-panel quality study only; official single-call matrix has a separate cost and protocol.")))


def lane(home, number):
    protected = str(PANEL.resolve()).casefold()
    def guard(event, args):
        if event == "open" and isinstance(args[0], str) and str(Path(args[0]).resolve()).casefold().startswith(protected):
            raise PermissionError("Sealed panel custody is unavailable in the worker")
    sys.addaudithook(guard)
    sys.path[:0] = [str(home/"src"), str(home/"tests/context")]
    import eaief
    eaief.__path__ = [str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    questions = json.loads((home/"public.json").read_bytes())
    if isinstance(questions, dict):
        questions = questions["questions"]
    assert len(questions) == len({q["id"] for q in questions}) == 24
    subset = list(enumerate(sorted(questions, key=lambda x:x["id"])))[number::2]
    cases = []
    for _, q in subset:
        key = q["id"]
        assert len(set(q["options"])) == 3
        cases.append(dict(case=key, question=q["question"], kind="value", unit="choice", options=["A","B","C"],
            req=dict(tenant="A",scope=key,epoch=4,as_of=18,required=["value"]),
            snap=dict(items=[dict(kind="value",text=q["record"],unit="record",scope=key,root="snapshot/"+key,
                                  approved=True,tenant="A",known=1,valid_from=1,valid_until=40)])))
    inputs = home/".runtime/verified"
    local = LocalModel(inputs,f.TEMP/"e3q11-llama",f.MODEL)
    proof = OUT / ("lane-"+str(number))
    proof.mkdir()
    assert local.weights_sha256 == read(ref(OUT/"registration.json"))["model_sha256"]
    with TemporaryDirectory(prefix="eaief-position-") as scratch:
        work = Path(scratch).resolve()
        with authority(inputs,f.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,cases) as env, local.server() as infer:
            native = ContextService(env["catalog"],env["gate"],work/"context.sqlite",local.tokenize,env["resolve_credential"])
            for idx,q in subset:
                revision=1
                for arm in (ARMS if idx%2==0 else ARMS[::-1]):
                    calls=[]
                    remaining=1024
                    for order,seed in enumerate((42,43,44)):
                        shift = order if arm=="rotation" else 0
                        options = q["options"][shift:]+q["options"][:shift]
                        suffix=" ".join(label+") "+v for label,v in zip("ABC",options))+" Respond with one letter."
                        revision+=1
                        env["grant"](q["id"],revision,dict(prompt_suffix=suffix,token_budget=1024,output_cap=2,
                            model_options=dict(seed=seed,temperature=0,grammar="root ::= [ABC]",stop=["\n"])))
                        entry=dict(seed=seed,shift=shift,options=options,started_at=stamp(),received=[])
                        def receive(task, strategy, body):
                            item=dict(task=task,body=json.loads(body),sha256=sha256(body).hexdigest())
                            entry["received"].append(item)
                            answer=infer(body)
                            item["response"]=answer
                            return answer
                        env["handler"][0]=receive
                        try:
                            ctx=native.prepare(q["id"],q["question"],"full")
                            packet=native.reopen(ctx)
                            tokens=len(local.tokenize(packet["prompt"]))
                            entry.update(context=ctx,prompt=packet["prompt"],documents=packet["documents"],input_tokens=tokens)
                            assert q["record"] in packet["prompt"]
                            if tokens+2<=remaining:
                                remaining-=tokens+2
                                before=len(env["receiver"])
                                entry["delivery"]=native.deliver(ctx)
                                assert len(env["receiver"])==before+1
                                entry["receiver"]=env["receiver"][-1]
                            else:
                                entry["budget_refused"]=True
                        except (ValueError,PermissionError,KeyError) as error:
                            entry["error"]=str(error)
                        entry["ended_at"]=stamp()
                        calls.append(entry)
                    frozen_file(proof/(str(idx)+"-"+arm+".json"),encoded(dict(id=q["id"],stratum=q["stratum"],arm=arm,calls=calls)))
                env["grant"](q["id"],revision+1,dict(allow=False))
                before=len(env["receiver"])
                try:
                    native.deliver(ctx)
                    refused=False
                except (PermissionError,ValueError):
                    refused=True
                frozen_file(proof/(str(idx)+"-withdrawal.json"),encoded(dict(id=q["id"],refused=refused,
                    before=before,after=len(env["receiver"]))))


def run():
    rule=register()
    gold=ref(PANEL/"commitment.json")
    public=ref(PANEL/"questions.json")
    source=read(read(ref(matrix.folder("fixed")/"result.json"))["protocol"])
    reg=frozen_file(OUT/"registration.json",encoded(dict(candidate=ref(matrix.PKG),registered_at=stamp(),method=rule,
        driver=ref(Path(__file__)),public=public,commitment=gold,model_sha256=source["model_sha256"])))
    started=stamp()
    with TemporaryDirectory(prefix="eaief-position-product-") as tmp:
        home=Path(tmp).resolve()
        f.candidate_env.CANDIDATE=matrix.PKG
        f.candidate_env.stage(home,"trial")
        shutil.copyfile(PANEL/"questions.json",home/"public.json")
        def execute(number):
            proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,"lane",home,str(number)],cwd=home,capture_output=True)
            (OUT/("process-"+str(number)+".log")).write_bytes(proc.stdout+proc.stderr)
            return proc.returncode
        with ThreadPoolExecutor(2) as pool:
            codes=list(pool.map(execute,range(2)))
    seal=frozen_file(OUT/"sealed-predictions.json",encoded(dict(registration=reg,candidate=ref(matrix.PKG),
        started_at=started,ended_at=stamp(),exit=codes,raw=[ref(p) for p in sorted(OUT.glob("lane-*/*.json"))])))
    assert codes==[0,0] and len(read(seal)["raw"])==72


if __name__=="__main__":
    if sys.argv[1:]==["register"]:
        register()
    elif sys.argv[1:2]==["lane"]:
        lane(Path(sys.argv[2]),int(sys.argv[3]))
    else:
        run()
