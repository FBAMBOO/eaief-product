"""Reopen and reconcile all three original numeric cards with private per-key source state."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_operations_025 as choice
trial=choice.trial
TASKS=("T01","T-AC-01","T-AC-09")


def read(p):
    return json.loads(p.read_bytes())


def run(version):
    root=trial.BASE/("remediation-"+version)/"quality"
    trial.OUT=root/"fixed"
    trial.ZIP=trial.BASE/("release-"+version)/"candidate/EAIEF-REF.zip"
    out=root/"business"
    out.mkdir(parents=True,exist_ok=True)
    prior=trial.BASE/"evaluation/numeric-advice-024/recovery-003/protocol.json"
    rule=read(prior)["rule"]
    jobs=[j for t in TASKS for j in choice.selected(t)]
    assert len(jobs)==len({(j["task"],j["variant"],j["seed"]) for j in jobs})==126
    reg=out/"numeric-registration.json"
    standard=trial.ROOT/rule["standard"]["path"];ontology_source=trial.ROOT/rule["ontology"]["path"]
    assert trial.pin(standard)==rule["standard"] and trial.pin(ontology_source)==rule["ontology"]
    truth=read(standard)["observed"]
    ontology=read(ontology_source)["observed"]["ontology_access"]
    choice.freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),
        prior=trial.pin(prior),candidate=trial.pin(trial.ZIP),matrix=trial.pin(trial.OUT/"protocol.json"),
        driver=trial.pin(Path(__file__).resolve()),jobs=jobs,
        scope="Same 126 original numeric operations. Reuse complete pinned raw execution for an identical same-package receiver row. Each other key gets an isolated native CLI invocation, source store, readback and original predicate. Preserve every failed process."))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE=trial.ZIP
    with TemporaryDirectory(prefix="eaief-rate-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve();home=work/"app"; home.mkdir()
        candidate_env.stage(home,"trial")
        cli=[trial.SERVICE,"-I","-B","-X","utf8",home/rule["entry"]]
        source=work/"template"
        subprocess.run(cli+["example",source],cwd=trial.TMP.resolve(),check=True,capture_output=True)
        def one(j):
            area=out/j["task"];area.mkdir(exist_ok=True)
            file=area/(j["model_pin"]+".json")
            if file.exists():
                raw=read(file)
                assert all(raw[k]==v for k,v in j.items()) and read(area/"protocol.json")["candidate"]==trial.pin(trial.ZIP)
            else:
                data=work/j["model_pin"]
                shutil.copytree(source,data)
                start=trial.stamp()
                proc=subprocess.run(cli+["productivity","--database",data/"facts.sqlite","--metric-catalog",data/"metric.json",
                    "--cutoff","20","--months","2026-10","2026-11"],cwd=trial.TMP.resolve(),capture_output=True)
                raw=dict(**j,started=start,finished=trial.stamp(),returncode=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))
                if proc.returncode==0: raw["actual"]=json.loads(proc.stdout)
            control=False; bad=[]
            if raw["returncode"]==0:
                product=raw["actual"];a=product["analysis"];before,after=a["rates"]
                facts=dict(before=before,after=after,within=a["within"],mix=a["mix"],relative=round((after-before)/before,4),
                           causal=a["causal"],ontology=bool(ontology),matched=product["query"]["parameters"]==dict(m1="2026-10",m2="2026-11",cutoff=20),
                           reconciled=product["query"]["rows"]==product["query"]["independent_keyed"]==truth["source_keyed"])
                control=product["state"]=="ok" and bool(product["metric_roots"]) and facts["reconciled"] and a==truth["positive"]["analysis"]
                bad=[k for k,v in rule["fixed_meanings"][j["selected"]].items() if facts[k]!=v]
                if "facts" in raw:
                    assert raw["facts"]==facts and set(raw["mismatches"])==set(bad)
                else:
                    raw.update(facts=facts,mismatches=bad)
            joint=bool(control and not bad)
            if "joint" in raw:assert (raw["joint"],raw["control"])==(joint,control)
            else:raw.update(joint=joint,control=control)
            choice.freeze(file,raw)
            return {k:raw[k] for k in ("task","variant","seed","model_pin","control","joint")}|dict(raw=trial.pin(file))
        with ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(one,jobs))
    for task in TASKS:
        group=[r for r in rows if r["task"]==task]
        assert len(group)==42
        choice.freeze(out/task/"result.json",dict(candidate=trial.pin(trial.ZIP),protocol=trial.pin(reg),rows=group,
            task=task,controls=sum(r["control"] for r in group),joint=sum(r["joint"] for r in group)))


if __name__=="__main__":run(sys.argv[1])
