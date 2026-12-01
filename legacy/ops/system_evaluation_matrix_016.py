"""Measure both pre-existing bounded-decision protocols on the exact selected release."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_choices as fixed
import system_evaluation_budget as free
from system_evaluation_case_cards import CANDIDATE

BASE=fixed.OUT.parent
LIMIT=4
MODES={"fixed":fixed,"free":free}

def folder(mode):return BASE/("decision-matrix-"+mode+"-016-r2")

def register():
    population=fixed.read(fixed.SPEC)
    key=fixed.OUT/"fixed-answers.json"
    runtime=fixed.read(BASE/"q06-release-016-r2/protocol.json")
    with fixed.MODEL.open("rb") as f:
        h=sha256()
        while block:=f.read(1024*1024):h.update(block)
    assert h.hexdigest()==runtime["model_sha256"]
    assert fixed.ref(CANDIDATE)==runtime["candidate"]
    for mode,module in MODES.items():
        out=folder(mode);out.mkdir(exist_ok=True)
        path=out/"protocol.json"
        previous=module.OUT/"protocol.json"
        plan=dict(revision="CR-F2-005",registered_at=fixed.read(path)["registered_at"] if path.exists() else fixed.now(),
            task="W12-T04, W12-F21, W12-F22; bounded business-decision measure",candidate=fixed.ref(CANDIDATE),
            driver=fixed.ref(Path(__file__).resolve()),worker=fixed.ref(Path(module.__file__).resolve()),arm_builder=fixed.ref(Path(fixed.__file__).resolve()),
            runtime_environment=runtime["environment"],model_sha256=h.hexdigest(),regime=mode,standard=fixed.ref(fixed.DATA),
            population=fixed.ref(fixed.SPEC),synthetic_sources=fixed.ref(fixed.SOURCES),preexisting_key=fixed.ref(key),
            previous_protocol=fixed.ref(previous),source_characters=640 if mode=="fixed" else "natural",
            cost_ceiling=dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0),
            rule="Use original registered options, seeds, source ablations, grammar and authoritative scope. Score missing or truncated as zero. "
                 "24 paired task clusters, seeds 42/43/44, 10000 bootstrap repetitions seeded 9246; one-sided criteria from the registered 95% interval: "
                 "positive lower bound for superiority and at least -0.05 for noninferiority. Record each budget regime separately.",
            measurements=len(population["task_ids"])*len(population["variants"])*len(population["seeds"]),maximum_concurrent_native_workers=LIMIT)
        if path.exists():assert fixed.read(path)==plan
        else:fixed.atomic(path,fixed.encoded(plan))

def run_worker(mode,home,i):
    module=MODES[mode]
    module.OUT=folder(mode)
    module.worker(home,i)

def summarize(mode):
    out=folder(mode);spec=fixed.read(fixed.SPEC);answers=fixed.read(fixed.OUT/"fixed-answers.json")
    rows={};stats={};refs=[]
    for i in range(4):
        file=out/f"worker-{i}.sqlite";refs.append(fixed.ref(file))
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for task,arm,seed,start,end,raw,pin in db.execute("select * from cells"):
                assert (task,arm,seed) not in rows and sha256(raw).hexdigest()==pin
                assert fixed.read(out/"protocol.json")["registered_at"]<=start<=end
                record=json.loads(raw);native=record["delivery"]
                ok=False
                if native:
                    assert native["body_sha256"]==record["receipt"]["sha256"] and record["receipt"]["body"]["seed"]==seed
                    assert native["input_tokens"]+native["response"]["tokens_predicted"]<=1024 and native["response"]["tokens_predicted"]<=2
                    ok=native["response"]["content"].strip()==answers[task][str(seed)] and not native["response"].get("truncated",False)
                rows[task,arm,seed]=int(ok)
                st=stats.setdefault(arm,dict(correct=0,total=0,input_tokens=0,output_tokens=0,over_limit=0))
                st["correct"]+=ok;st["total"]+=1;st["over_limit"]+=native is None
                if native:
                    st["input_tokens"]+=native["input_tokens"];st["output_tokens"]+=native["response"]["tokens_predicted"]
    assert set(rows)=={(t,a,s) for t in spec["task_ids"] for a in spec["variants"] for s in spec["seeds"]}
    diff=[sum(rows[t,"D_full",s]-rows[t,"baseline",s] for s in spec["seeds"])/3 for t in sorted(spec["task_ids"])]
    rng=Random(9246);draws=sorted(sum(rng.choices(diff,k=24))/24 for _ in range(10000))
    fixed.atomic(out/"result.json",fixed.encoded(dict(protocol=fixed.ref(out/"protocol.json"),finished=fixed.now(),measurements=len(rows),
        stats=stats,correct=sum(rows.values()),full_minus_baseline_95=[draws[249],draws[9749]],superior=draws[249]>0,noninferior=draws[249]>=-0.05,rows=refs)))

def run():
    register()
    fixed.candidate_env.CANDIDATE=CANDIDATE
    with TemporaryDirectory(prefix="e3blind-") as temp:
        home=Path(temp).resolve();fixed.candidate_env.stage(home,"trial")
        def execute(job):
            mode,i=job
            result=subprocess.run([fixed.SERVICE,"-I","-B","-X","utf8",__file__,mode,home,str(i)],cwd=home,capture_output=True)
            if result.returncode:
                failed=folder(mode)/f"worker-{i}-failure-{fixed.now().replace(':','-')}.json"
                fixed.atomic(failed,fixed.encoded(dict(code=result.returncode,stderr=result.stderr.decode("utf8","replace"))))
                raise RuntimeError(result.stderr.decode("utf8","replace")[-900:])
        for mode in MODES:
            if (folder(mode)/"result.json").exists():continue
            with ThreadPoolExecutor(LIMIT) as pool:list(pool.map(execute,[(mode,i) for i in range(4)]))
            summarize(mode)

if __name__=="__main__":
    if len(sys.argv)==4:run_worker(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]))
    elif len(sys.argv)==2 and sys.argv[1]=="register":register()
    else:run()
