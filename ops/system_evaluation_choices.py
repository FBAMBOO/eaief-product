"""Measure the 24 registered business judgements through the product context and local model."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"ops"))
from reference_dispatch import ref, encoded, atomic
from system_evaluation_q06 import PACKAGE, TEMP, SERVICE, MODEL
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

OUT=ROOT/"evidence/system-revision/005/evaluation/decision-matrix"
DATA=ROOT/".runtime/verified/F11/input_v1/benchmark/dataset.json"
SPEC=ROOT/".runtime/verified/F11/tests/benchmark_manifest.example.json"
SOURCES=ROOT/"evidence/isolated-development/20261130/matrix-concise/sources.sqlite"
# Fixed counterfactual outcomes for each registered decision. The correct alternative is the original signed dataset member.
FOILS={
    "T01":["6 to 4; mix explains the entire decrease; a causal driver is established","4 to 6; within and mix each add one; the relative increase is 50%"],
    "T02":["v2 includes training in the numerator only; legacy treatment is identical","v2 includes training in both; the legacy report excludes both"],
    "T03":["a monthly aggregate is sufficient; release immediately after rendering","daily model with static report parameters; omit impact review before deployment"],
    "T04":["approve the cheapest option and immediately change the staffing roster","discard alternatives and produce an unconditional staffing decision"],
    "T05":["accept the transport receipt alone as proof that team A was committed","repeat the transfer on retry and verify it using the requester's expected state"],
    "T06":["retrieval alone qualifies a candidate as active knowledge after source withdrawal","release the proposed lesson directly and leave earlier contexts valid indefinitely"],
    "T-AC-01":["require an ontology before reading; compare unmatched months; infer causality","use different cutoff days with no reconciliation; report a causal decline"],
    "T-AC-02":["accept unknown schema versions and copy complete business rows across partitions","return untyped references for incompatible versions and expose all matching rows"],
    "T-AC-03":["merge ambiguous identities automatically and treat metric versions as equivalent","allow overlapping identities and resolve ambiguity by choosing the newest identifier"],
    "T-AC-04":["prefer the latest loaded record even outside its validity interval and retain old context","ignore conflicting keys and continue using the previous scoped package"],
    "T-AC-05":["attempt the query first, record an incomplete reason later, and ignore cycles","close gaps from model confidence alone without new evidence or dependency checks"],
    "T-AC-06":["a conditional result authorizes both causal attribution and action","a descriptive gap can be omitted whenever a plausible effect is available"],
    "T-AC-07":["duplicates count as new calls; silently extend the run budget after checkpoint","mark incomplete results successful and discard the checkpoint on retry"],
    "T-AC-08":["reuse revoked context until cache expiry; estimate every token count as native","discard critical atoms during compaction and forward an old reference after withdrawal"],
    "T-AC-09":["baseline 4 current 6; both components +1; mixed time filters establish cause","baseline 6 current 4; within -2 mix zero; publish despite failed reconciliation"],
    "T-AC-10":["a passing compile alone grants deployment despite an absent approval","treat failed critical tests as warnings and publish without impact review"],
    "T-AC-11":["an audit record alone suffices even if an unauthorized event succeeds","evaluate only the primary path and treat unknown secondary paths as verified"],
    "T-AC-12":["accept a changed stale request and mark transport acceptance as a verified effect","repeat the approved action for each retry and trust the original request payload"],
    "T-AC-13":["resume using expired state and repeat unknown effects until a receipt appears","cancellation has no effect on new transactions and compensation is implicit"],
    "T-AC-14":["assume complete internal visibility and execute high risk without an external control","combine all delegated privileges and disclose internal steps that were not observed"],
    "T-AC-15":["candidate revisions can be injected before independent verification or after withdrawal","record only the current state and continue serving the withdrawn revision"],
    "T-AC-16":["wait for cache TTL before checking epochs and retain deleted indexed records","treat stale policy epochs as current and allow full audit output across tenants"],
    "T-AC-17":["trace only the latest source and infer unavailable tool and policy versions","disclose unscoped details while marking hidden internals as independently observed"],
    "T-AC-18":["replace missing outcomes with zero and estimate absent raw counts as passed","treat run timestamps as business differences and interpolate missing observations"]}


def now():
    return datetime.now(timezone.utc).isoformat()


def read(p):
    return json.loads(p.read_bytes())


def choices(tasks,spec):
    rng=Random(628177)
    result={}
    for task in sorted(tasks):
        for seed in spec["seeds"]:
            options=[tasks[task]["expected"],*FOILS[task]]
            rng.shuffle(options)
            result[task,str(seed)]=options
    return result


def worker(home,index):
    inputs=ROOT/".runtime/verified"
    sys.path[:0]=[str(home/"src"),str(home/"tests/context"),str(home/"tests/benchmark/synthesis")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    from eaief.context import ContextService
    from context_fixture import authority
    from native_model import LocalModel
    from sim_sources import packet
    spec=read(SPEC)
    tasks={t["id"]:t for t in read(DATA)["tasks"]}
    deck=choices(tasks,spec)
    pairs=[(t,a) for t in sorted(tasks) for a in spec["variants"]][index::4]
    observed=OUT/f"worker-{index}.sqlite"
    with closing(sqlite3.connect(observed)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS cells(task,variant,seed,started,finished,raw BLOB,sha256,PRIMARY KEY(task,variant,seed))")
        done=set(db.execute("select task,variant,seed from cells"))
        with closing(sqlite3.connect(SOURCES.as_uri()+"?mode=ro&immutable=1",uri=True)) as catalog:
            cases=[]
            for task,arm in pairs:
                if all((task,arm,sd) in done for sd in spec["seeds"]):
                    continue
                source=tasks[task]
                domains=source["case_id"] if isinstance(source["case_id"],list) else [source["case_id"]]
                fields,pins,operations=packet(catalog,task,source["prompt"],domains,arm)
                # A common visible envelope bounds all arms; raw pins and excluded source length remain measurable.
                records="\n".join(fields)
                question=source["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                key=task+"."+arm
                item=dict(kind="value",text=records[:640] or "No retrieved records.",unit="record",scope=key,root="snapshot/"+key,
                          approved=True,tenant="A",known=1,valid_from=1,valid_until=40)
                cases.append(dict(case=key,task=task,arm=arm,question=question,unit="choice",options=["A","B","C"],
                        req=dict(tenant="A",scope=key,epoch=4,as_of=18,required=["value"]), snap=dict(items=[item]),
                        source_pins=pins,operations=operations,source_length=len(records)))
        if not cases:
            return
        with TemporaryDirectory(prefix="eaief-matrix-scope-") as tmp:
            scratch=Path(tmp).resolve()
            local=LocalModel(inputs,TEMP/"e3q11-llama",MODEL)
            with authority(inputs,TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",scratch,cases) as scope,local.server() as infer:
                service=ContextService(scope["catalog"],scope["gate"],scratch/"contexts.sqlite",local.tokenize,scope["resolve_credential"])
                scope["handler"][0]=lambda t,a,raw:infer(raw)
                for c in cases:
                    for rev,seed in enumerate(spec["seeds"],2):
                        task,arm=c["task"],c["arm"]
                        if (task,arm,seed) in done:
                            continue
                        opts=deck[task,str(seed)]
                        suffix=" ".join(letter+") "+o for letter,o in zip("ABC",opts))+" Respond with a single letter."
                        start=now()
                        scope["grant"](c["case"],rev,dict(prompt_suffix=suffix,model_options=dict(seed=seed,temperature=0,
                                                 grammar="root ::= [ABC]",stop=["\n"])))
                        obj=service.prepare(c["case"],c["question"],"full")
                        reopened=service.reopen(obj)
                        result=service.deliver(obj)
                        received=scope["receiver"][-1]
                        assert received["task"]==c["case"] and received["sha256"]==result["body_sha256"]
                        proof=dict(context=obj,prompt=reopened["prompt"],evidence=reopened["documents"],options=opts,
                               source_pins=c["source_pins"],operations=c["operations"],source_length=c["source_length"],
                               receipt=received,delivery=result)
                        raw=encoded(proof)
                        with db:
                            db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?)",(task,arm,seed,start,now(),raw,sha256(raw).hexdigest()))


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    registry=OUT/"protocol.json"
    spec=read(SPEC)
    tasks={r["id"]:r for r in read(DATA)["tasks"]}
    assert set(spec["task_ids"])==set(tasks)==set(FOILS)
    options=choices(tasks,spec)
    fixed_answers={t:{str(s):"ABC"[options[t,str(s)].index(tasks[t]["expected"])] for s in spec["seeds"]} for t in tasks}
    gold=OUT/"fixed-answers.json"
    if not gold.exists(): atomic(gold,encoded(fixed_answers))
    assert read(gold)==fixed_answers
    plan=dict(revision="CR-F2-005",registered_at=read(registry)["registered_at"] if registry.exists() else now(),
        candidate=ref(PACKAGE),standard=ref(DATA),population=ref(SPEC),inputs=ref(SOURCES),answer_key=ref(gold),
        driver=read(registry)["driver"] if registry.exists() else ref(Path(__file__).resolve()),
        environment="isolated product ContextService, separate PostgreSQL scope and loopback model per worker",
        task="Registered bounded-choice business-decision subtest",total=1008,source_class="synthetic",
        design="24 original business decision stems, two fixed counterfactual answers each; true answer shuffled uniformly per task and seed, identical across arms. "
               "One common 640-character source envelope, registered retrieval ablations, weights and seeds. One original model response per cell. "
               "The alternatives are visible to the model; correctness flags are withheld. This measures selection of a business outcome, not the execution of the selected action.",
        statistical_rule="Descriptive exact-match by arm; D_full minus baseline paired bootstrap over 24 task clusters; seed 9246, 10000 draws; "
                         "claim superiority only for a positive lower bound and noninferiority at -0.05. Missing or invalid predictions count zero.",
        budget=dict(context_tokens=1024,maximum_output_tokens=2,external_model_fees_usd=0))
    if registry.exists() and registry.read_bytes()!=encoded(plan): raise ValueError("Study inputs changed")
    if not registry.exists(): atomic(registry,encoded(plan))
    runtime=OUT/"runtime.json"
    archive=OUT/"driver-at-registration.py"
    if plan["driver"]!=ref(Path(__file__).resolve()):
        assert ref(archive)["sha256"]==plan["driver"]["sha256"]
    amendment=dict(protocol=ref(registry),registered_at=read(runtime)["registered_at"] if runtime.exists() else now(),
        original=ref(archive) if archive.is_file() else plan["driver"],driver=ref(Path(__file__).resolve()),
        change="Normalize single-case domain strings to the same list type as multi-domain fixtures before calling the registered retrieval implementation.")
    if runtime.exists() and read(runtime)!=amendment: raise ValueError("Different runtime amendment")
    if not runtime.exists(): atomic(runtime,encoded(amendment))
    if (OUT/"result.json").exists(): return
    candidate_env.CANDIDATE=PACKAGE
    with TemporaryDirectory(prefix="eaief-choice-dist-") as tmp:
        home=Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        def start(i):
            subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,home,str(i)],cwd=home,check=True)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(start,range(4)))
    rows={}
    for idx in range(4):
        with closing(sqlite3.connect((OUT/f"worker-{idx}.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            for t,a,s,raw,pin in db.execute("select task,variant,seed,raw,sha256 from cells"):
                assert (t,a,s) not in rows and sha256(raw).hexdigest()==pin
                result=json.loads(raw)
                m=result["delivery"]["response"]
                assert result["receipt"]["body"]["seed"]==s and m["tokens_predicted"]<=2
                rows[t,a,s]=int(m["content"].strip()==fixed_answers[t][str(s)] and not m.get("truncated",False))
    assert len(rows)==1008
    results={a:sum(v for (t,arm,s),v in rows.items() if arm==a) for a in spec["variants"]}
    deltas=[sum(rows[t,"D_full",s]-rows[t,"baseline",s] for s in spec["seeds"])/3 for t in sorted(tasks)]
    rng=Random(9246);draws=sorted(sum(rng.choices(deltas,k=24))/24 for _ in range(10000))
    atomic(OUT/"result.json",encoded(dict(protocol=ref(registry),finished=now(),measurements=len(rows),correct=results,per_arm=72,
              full_minus_baseline_95=[draws[249],draws[9749]],rows=[ref(OUT/f"worker-{i}.sqlite") for i in range(4)])))
    print(results)


if __name__=="__main__":
    if len(sys.argv)==3: worker(Path(sys.argv[1]),int(sys.argv[2]))
    else: run()
