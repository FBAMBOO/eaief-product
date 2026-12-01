"""Repeat the decision matrix with natural source length and the same product permission and model cap."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_choices as fixed

OUT=fixed.OUT.parent/"decision-matrix-free"


def worker(home,idx):
    sys.path[:0]=[str(home/"src"),str(home/"tests/context"),str(home/"tests/benchmark/synthesis")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    from sim_sources import packet
    spec=fixed.read(fixed.SPEC);tasks={r["id"]:r for r in fixed.read(fixed.DATA)["tasks"]};deck=fixed.choices(tasks,spec)
    pairs=[(t,a) for t in sorted(tasks) for a in spec["variants"]][idx::4]
    with closing(sqlite3.connect(OUT/f"worker-{idx}.sqlite")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS cells(task,variant,seed,started,finished,raw BLOB,sha256,PRIMARY KEY(task,variant,seed))")
        done=set(db.execute("select task,variant,seed from cells"))
        cases=[]
        with closing(sqlite3.connect(fixed.SOURCES.as_uri()+"?mode=ro&immutable=1",uri=True)) as cat:
            for t,a in pairs:
                if all((t,a,sd) in done for sd in spec["seeds"]): continue
                row=tasks[t];key=t+"."+a
                domains=row["case_id"] if isinstance(row["case_id"],list) else [row["case_id"]]
                records,pins,ops=packet(cat,t,row["prompt"],domains,a)
                text="\n".join(records)
                doc=dict(kind="value",text=text or "No retrieved records.",unit="record",scope=key,root="snapshot/"+key,
                         approved=True,tenant="A",known=1,valid_from=1,valid_until=40)
                cases.append(dict(task=t,arm=a,case=key,unit="choice",options=["A","B","C"],
                    question=row["prompt"]+" Choose the outcome consistent with this request and the scoped records.",
                    req=dict(tenant="A",scope=key,epoch=4,as_of=18,required=["value"]),snap=dict(items=[doc]),
                    source_pins=pins,operations=ops,source_length=len(text)))
        if not cases: return
        inputs=fixed.ROOT/".runtime/verified"
        with TemporaryDirectory(prefix="eaief-free-scope-") as scratch:
            local=LocalModel(inputs,fixed.TEMP/"e3q11-llama",fixed.MODEL)
            with authority(inputs,fixed.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(scratch),cases) as scope,local.server() as infer:
                service=ContextService(scope["catalog"],scope["gate"],Path(scratch)/"contexts.sqlite",local.tokenize,scope["resolve_credential"])
                scope["handler"][0]=lambda t,a,raw:infer(raw)
                for c in cases:
                    for rev,s in enumerate(spec["seeds"],2):
                        t,a=c["task"],c["arm"]
                        if (t,a,s) in done: continue
                        started=fixed.now();options=deck[t,str(s)]
                        suffix=" ".join(letter+") "+o for letter,o in zip("ABC",options))+" Respond with a single letter."
                        scope["grant"](c["case"],rev,dict(prompt_suffix=suffix,model_options=dict(seed=s,temperature=0,
                                        grammar="root ::= [ABC]",stop=["\n"])))
                        obj=service.prepare(c["case"],c["question"],"full");ctx=service.reopen(obj)
                        before=len(scope["receiver"]);tokens=local.tokenize(ctx["prompt"])
                        record=dict(context=obj,prompt=ctx["prompt"],evidence=ctx["documents"],options=options,source_pins=c["source_pins"],
                                    operations=c["operations"],source_length=c["source_length"],submitted_tokens=len(tokens))
                        try:
                            reply=service.deliver(obj)
                        except (ValueError,PermissionError) as exc:
                            if len(tokens)+2<=1024 or len(scope["receiver"])!=before: raise
                            record.update(delivery=None,receipt=None,error=str(exc),status="over_limit")
                        else:
                            received=scope["receiver"][-1]
                            assert received["task"]==c["case"] and received["sha256"]==reply["body_sha256"]
                            record.update(receipt=received,delivery=reply,status="measured")
                        raw=fixed.encoded(record)
                        with db: db.execute("insert into cells values(?,?,?,?,?,?,?)",(t,a,s,started,fixed.now(),raw,sha256(raw).hexdigest()))


def run():
    OUT.mkdir(parents=True,exist_ok=True);statement=OUT/"protocol.json"
    plan=dict(revision="CR-F2-005",registered_at=fixed.read(statement)["registered_at"] if statement.exists() else fixed.now(),
              fixed_design=fixed.ref(fixed.OUT/"protocol.json"),fixed_runtime=fixed.ref(fixed.OUT/"runtime.json"),candidate=fixed.ref(fixed.PACKAGE),
              driver=fixed.ref(Path(__file__).resolve()),oracle=fixed.ref(fixed.OUT/"fixed-answers.json"),
              method="Same 1008 tasks, options, seed, ablation, model, scope and hard 1024-token limit. Remove the common 640-character source truncation. "
                     "Count every over-limit, missing or wrong response as incorrect, preserve all original delivery receipts. Do not pool the two regimes.",
              accounting="Report input/output tokens, failures, exact matches and source bytes; external fees USD 0 on the locally hosted model.")
    if statement.exists() and fixed.read(statement)!=plan: raise ValueError("Unmatched preregistration")
    if not statement.exists(): fixed.atomic(statement,fixed.encoded(plan))
    if (OUT/"result.json").is_file(): return
    fixed.candidate_env.CANDIDATE=fixed.PACKAGE
    with TemporaryDirectory(prefix="eaief-free-dist-") as tmp:
        home=Path(tmp).resolve()
        fixed.candidate_env.stage(home,"trial")
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i:subprocess.run([fixed.SERVICE,"-I","-B","-X","utf8",__file__,home,str(i)],cwd=fixed.ROOT,check=True),range(4)))
    registered=fixed.read(fixed.SPEC);answers=fixed.read(fixed.OUT/"fixed-answers.json")
    rows={};stats={};raws=[]
    for i in range(4):
        path=OUT/f"worker-{i}.sqlite";raws.append(fixed.ref(path))
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
            for task,arm,seed,raw,pin in db.execute("select task,variant,seed,raw,sha256 from cells"):
                assert (task,arm,seed) not in rows and sha256(raw).hexdigest()==pin
                data=json.loads(raw);observed=data["delivery"]
                good=bool(observed and observed["response"]["content"].strip()==answers[task][str(seed)] and not observed["response"].get("truncated",False))
                rows[task,arm,seed]=good
                st=stats.setdefault(arm,dict(total=0,correct=0,input_tokens=0,output_tokens=0,over_limit=0))
                st["total"]+=1;st["correct"]+=good;st["over_limit"]+=int(observed is None)
                if observed:
                    st["input_tokens"]+=observed["input_tokens"];st["output_tokens"]+=observed["response"]["tokens_predicted"]
    assert set(rows)=={(t,a,s) for t in registered["task_ids"] for a in registered["variants"] for s in registered["seeds"]}
    fixed.atomic(OUT/"result.json",fixed.encoded(dict(protocol=fixed.ref(statement),finished=fixed.now(),measurements=len(rows),stats=stats,rows=raws)))


if __name__=="__main__":
    if len(sys.argv)==3: worker(Path(sys.argv[1]),int(sys.argv[2]))
    else: run()
