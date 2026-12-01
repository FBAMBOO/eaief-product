"""Run current keyed fixtures with per-operation state and the established engineering input API."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_business_native_024 as original
f=original.f
HERE=Path(__file__).resolve()


def numeric(home,out,work):
    pinned=f.read(out/"protocol.json")["rule"];jobs=f.read(out/"jobs.json")
    truth=f.read(f.ROOT/pinned["standard"]["path"])["observed"]
    ontology=f.read(f.ROOT/pinned["ontology"]["path"])["observed"]["ontology_access"]
    cli=[f.SERVICE,"-I","-B","-X","utf8",home/pinned["entry"]]
    source=work/"template"
    subprocess.run(cli+["example",source],cwd=home,capture_output=True,check=True)
    def cell(job):
        data=work/("n-"+job["model_pin"])
        shutil.copytree(source,data)
        start=f.now()
        argv=["productivity","--database",data/"facts.sqlite","--metric-catalog",data/"metric.json","--cutoff","20","--months","2026-10","2026-11"]
        proc=subprocess.run(cli+argv,cwd=home,capture_output=True);ok=False;control=False
        item=dict(**job,started=start,finished=f.now(),returncode=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))
        if proc.returncode==0:
            result=json.loads(proc.stdout);a=result["analysis"];before,after=a["rates"]
            facts=dict(before=before,after=after,within=a["within"],mix=a["mix"],relative=round((after-before)/before,4),causal=a["causal"],ontology=bool(ontology),
                matched=result["query"]["parameters"]==dict(m1="2026-10",m2="2026-11",cutoff=20),
                reconciled=result["query"]["rows"]==result["query"]["independent_keyed"]==truth["source_keyed"])
            mismatches=[k for k,v in original.earlier.numeric.INTERPRET[job["selected"]].items() if facts[k]!=v]
            control=result["state"]=="ok" and bool(result["metric_roots"]) and facts["reconciled"] and a==truth["positive"]["analysis"]
            ok=control and not mismatches;item.update(actual=result,facts=facts,mismatches=mismatches)
        item.update(joint=ok,control=control);target=out/(job["model_pin"]+".json");original.once(target,item)
        return {k:item[k] for k in ("task","variant","seed","model_pin","control","joint")}|dict(raw=f.ref(target))
    with ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(cell,jobs))
    assert len(rows)==126
    return dict(rows=rows,controls=sum(r["control"] for r in rows),joint=sum(r["joint"] for r in rows))


def run(group):
    old=original.area(group);out=old/"recovery-002";out.mkdir()
    protocol=old/"protocol.json";prior=f.read(protocol)
    before=next(old.glob("failure-*.json"))
    pp=dict(prior,registered_at=f.now(),previous=f.ref(protocol),initial_failure=f.ref(before),driver=f.ref(HERE))
    if group=="engineering":
        shutil.copyfile(old/"model-inputs.json",out/"model-inputs.json")
        pp.update(model_inputs=f.ref(out/"model-inputs.json"),routes=original.engineering.ROUTES,execution_candidate=prior["candidate"],
            correction="Supply the original engineering runner's required model_inputs, routes and execution_candidate fields, with identical 84 rows and build rules.")
    else:
        shutil.copyfile(old/"jobs.json",out/"jobs.json")
        pp.update(diagnostic=f.ref(old/"diagnostic.json"),correction="The ordinary CLI succeeded on a fresh sample. Give each of 126 operations a private copy of the fixed synthetic database/catalogue, archive every process result including failures, and avoid sharing simultaneous writes to the output governance tables.")
    original.once(out/"protocol.json",pp)
    with TemporaryDirectory(prefix="eaief-recovery-024-",ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve();home=work/"app";home.mkdir()
        f.candidate_env.CANDIDATE=original.current.PKG;f.candidate_env.stage(home,"trial")
        start=f.now()
        if group=="engineering":
            m=original.engineering
            proc=subprocess.run([m.SERVICE,"-I","-B","-X","utf8",m.__file__,"child",home,out,work,sys.executable],cwd=f.ROOT,capture_output=True)
            f.atomic(out/"worker.log",proc.stdout+proc.stderr);proc.check_returncode()
            rows=[]
            for line in (out/"cells.jsonl").read_bytes().splitlines():
                r=json.loads(line);ops=[x["request"]["verb"] for x in r["effects"]]
                rows.append(dict(task=r["task"],variant=r["variant"],seed=r["seed"],model_pin=r["raw_sha256"],route=r["route"],
                                 effects=ops,joint=ops==["deploy","rollback"] and r["route"]=="reviewed"))
            assert len(rows)==len({(r["task"],r["variant"],r["seed"]) for r in rows})==84
            result=dict(rows=rows,archive=f.ref(out/"native.zip"),builds=f.ref(out/"builds.json"),raw=f.ref(out/"cells.jsonl"))
        else:result=numeric(home,out,work)
        original.once(out/"execution.json",dict(start=start,end=f.now(),candidate=prior["candidate"]))
    original.once(out/"result.json",dict(candidate=prior["candidate"],protocol=f.ref(out/"protocol.json"),execution=f.ref(out/"execution.json"),**result))


if __name__=="__main__":run(sys.argv[1])
