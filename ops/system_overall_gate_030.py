"""Replay the two frozen overall quality gate arms on the original 24 tasks in both regimes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial

AREA=trial.BASE/"remediation-030/gate"
ZIP=trial.BASE/"release-030/candidate/EAIEF-REF.zip"
MODES=("fixed","free")
ARMS=("baseline","D_full")
BUILDER=trial.ROOT/"tests/benchmark/synthesis/sim_sources.py"

def read(path):return json.loads(path.read_bytes())

def prior(mode):
    return trial.BASE/"evaluation"/("decision-matrix-"+mode+"-024")

def register():
    AREA.mkdir(parents=True,exist_ok=True)
    reg=AREA/"registration.json";sources={}
    for mode in MODES:
        (AREA/mode).mkdir(exist_ok=True)
        old=prior(mode);protocol=read(old/"protocol.json")
        standard=read(trial.ROOT/protocol["standard"]["path"])
        metadata={t["id"]:{"prompt":t["prompt"],"domains":t["case_id"] if isinstance(t["case_id"],list) else [t["case_id"]]} for t in standard["tasks"]}
        freeze(AREA/"public-task-metadata.json",metadata)
        sources[mode]=dict(parent=trial.pin(old/"protocol.json"),control=read(old/"result.json")["rows"],
                           frozen_fields={k:protocol[k] for k in ("population","standard","preexisting_key","synthetic_sources","source_characters","cost_ceiling","model_sha256","rule")})
        for file in sources[mode]["control"]:
            assert trial.pin(trial.ROOT/file["path"])==file
    assert len(metadata)==24 and trial.pin(ZIP)["sha256"]=="23aa17fb3e0b97e3747305a770c3368cd4287c39323e17514f94210cf82bd501"
    freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),candidate=trial.pin(ZIP),
        driver=trial.pin(Path(__file__).resolve()),native_driver=trial.pin(Path(trial.__file__).resolve()),source_builder=trial.pin(BUILDER),
        public_metadata=trial.pin(AREA/"public-task-metadata.json"),sources=sources,seeds=[42,43,44],arms=ARMS,
        per_regime=144,denominator=288,maximum_concurrent_models=3,
        method="Run the frozen source recipe, zero source SQL statements for the baseline, full source SQL for D_full. Verify every result against 024's original source bytes, pins and operations before a fresh ordinary 030 ContextService model delivery. Use only unmarked original alternatives, questions and model settings. No specialized operations; no answer key loaded in a model worker."))
    return reg

def worker(mode,home,index):
    trial.OUT=AREA/mode;trial.OLD=prior(mode);original=trial.original
    sys.path.insert(0,str(BUILDER.parent));from sim_sources import packet
    metadata=read(AREA/"public-task-metadata.json");reg=read(AREA/"registration.json")
    source=reg["sources"][mode]["frozen_fields"]["synthetic_sources"];catalog=trial.ROOT/source["path"]
    assert trial.pin(catalog)==source and trial.pin(BUILDER)==reg["source_builder"]
    def selected(i):
        cases=[c for c in original(i) if c["arm"] in ARMS]
        proof=[]
        with closing(sqlite3.connect(catalog.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for c in cases:
                task,arm=c["task"],c["arm"];source_info=metadata[task];statements=[]
                assert c["question"]==source_info["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                db.set_trace_callback(statements.append)
                parts,pins,ops=packet(db,task,source_info["prompt"],source_info["domains"],arm)
                db.set_trace_callback(None)
                joined="\n".join(parts)
                text=(joined[:640] if mode=="fixed" else joined) or "No retrieved records."
                assert c["snap"]["items"][0]["text"]==text
                c["snap"]["items"][0]["text"]=text
                assert set(c["seeds"])=={42,43,44}
                for arg in c["seeds"].values():
                    assert (pins,ops,len(joined))==(arg[3],arg[4],arg[5])
                if arm=="baseline":assert not any((statements,pins,ops,joined))
                else:assert statements and pins and ops and joined
                proof.append(dict(task=task,variant=arm,sql_statements=len(statements),source_pins=pins,operations=ops,
                                  source_length=len(joined),delivered_text_sha256=trial.sha256(text.encode()).hexdigest()))
        freeze(trial.OUT/f"source-{i}.json",proof)
        return cases
    trial.original=selected
    trial.worker(home,index)

def run():
    reg=register();expected=read(AREA/"public-task-metadata.json")
    end=AREA/"end.json"
    if end.exists():
        prior_seal=read(end)
        for part in prior_seal["regimes"].values():
            for file in part["rows"]+part["sources"]:assert trial.pin(trial.ROOT/file["path"])==file
        print(trial.pin(end));return
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="ea-gate030-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        completed={}
        for mode in MODES:
            folder=AREA/mode
            def start(i):
                with (folder/f"worker-{i}.log").open("ab") as log:
                    subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",mode,home,str(i)],
                                   cwd=home,stdout=log,stderr=log,check=True)
            with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(start,range(3)))
            dbs=sorted(folder.glob("worker-*.sqlite"));keys=[]
            for file in dbs:
                with closing(sqlite3.connect(file.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                    keys+=db.execute("SELECT task,variant,seed FROM cells").fetchall()
            assert len(keys)==144 and set(keys)=={(t,a,s) for t in expected for a in ARMS for s in (42,43,44)}
            completed[mode]=dict(rows=[trial.pin(p) for p in dbs],sources=[trial.pin(folder/f"source-{i}.json") for i in range(3)])
        freeze(end,dict(finished=trial.stamp(),registration=trial.pin(reg),candidate=trial.pin(ZIP),regimes=completed))
        print(trial.pin(end))

if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(sys.argv[2],Path(sys.argv[3]),int(sys.argv[4]))
    else:run()
