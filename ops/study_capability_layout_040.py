"""Separate source content, placement and the scope instruction for the registered 035/7B receiver."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import AREA as CAP, DESCRIPTOR, ZIP, bind_host, trial
from system_retrieval_envelope_diagnosis_033 import prompts
from verify_system_original_quality_025 import load
from verify_system_policy_seal import wire
from verify_system_reuse import checked, digest, read, ref
from verify_system_root_causes_025 import immutable

AREA=CAP.parent.parent/"remediation-040/layout"


def run():
    source=ref(CAP/"review/overall-gate.json")
    grade=read(checked(source))
    jobs={}
    for mode,panel in grade["regimes"].items():
        rows=load(panel["evidence"])
        for task,seed in panel["gains"]+panel["harms"]:
            base,full=(rows[task,arm,seed][1] for arm in ("baseline","D_full"))
            jobs[mode,task,seed]=(base,full,dict(prompts(base,full)))
    assert len(jobs)==8
    AREA.mkdir(parents=True,exist_ok=True)
    plan=AREA/"registration.json"
    prereg=immutable(plan,dict(registered_at=read(plan)["registered_at"] if plan.exists() else trial.stamp(),
        original=source,package=ref(ZIP),descriptor=ref(DESCRIPTOR),program=ref(Path(__file__).resolve()),
        design=ref(Path(__file__).with_name("system_retrieval_envelope_diagnosis_033.py")),
        scorer=ref(Path(__file__).with_name("verify_capability_layout_040.py")),
        preceding_run=ref(CAP.parent.parent/"remediation-039/evidence-scope/end.json"),
        keys=sorted(jobs),conditions=sorted(next(iter(jobs.values()))[2]),
        method="Both signs of every native 7B discordance, both budgets. Factorially vary only body, section order and scope note at fixed full attributes. Match both original anchors. Diagnostic, zero qualification credit."))
    end=AREA/"end.json"
    raw=AREA/"receiver.sqlite"
    if end.exists():
        assert read(end)["registration"]==prereg and read(end)["raw"]==ref(raw)
        return ref(end)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=ZIP
    with TemporaryDirectory(prefix="eaief-layout-040-",ignore_cleanup_errors=True) as tmp, closing(sqlite3.connect(raw)) as db:
        home=Path(tmp);candidate_env.stage(home,"trial")
        model=bind_host(home)(home/".runtime/verified",trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
        db.execute("CREATE TABLE IF NOT EXISTS cells(mode,task,seed,condition,started,finished,raw BLOB,sha256,PRIMARY KEY(mode,task,seed,condition))")
        done=set(db.execute("SELECT mode,task,seed,condition FROM cells"))
        with model.server() as infer:
            for key,(base,full,conditions) in sorted(jobs.items()):
                for name,prompt in conditions.items():
                    if (*key,name) in done:continue
                    body=dict(full["receipt"]["body"],prompt=model.tokenize(prompt))
                    assert len(body["prompt"])+body["n_predict"]<=1024
                    started=trial.stamp();response=infer(wire(body))
                    assert response["prompt"]==prompt and not response["truncated"]
                    blob=wire(dict(prompt=prompt,body=body,response=response,submitted_sha256=digest(wire(body))))
                    with db:db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?,?)",(*key,name,started,trial.stamp(),blob,digest(blob)))
        assert db.execute("SELECT count(*) FROM cells").fetchone()==(80,)
    return immutable(end,dict(finished=trial.stamp(),registration=prereg,raw=ref(raw)))


if __name__=="__main__":print(run())
