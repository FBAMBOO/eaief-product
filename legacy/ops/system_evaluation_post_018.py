"""Re-execute changed interfaces and previously uncertain effects on native release 018."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as matrix
import system_evaluation_workflows_016 as workflows
import system_evaluation_advice as advice
import system_evaluation_host_replica_shards as host
import system_numeric_decisions as numeric
import system_matrix_retest_018 as source
f=matrix.fixed;BASE=matrix.BASE;CAND=BASE.parent/"release-018/candidate/EAIEF-REF.zip"
GROUP={"numeric":"numeric-advice","policy":"t02-release","resource":"resource-workflow","host":"host-unknown"}
OLD={n:BASE/(label+"-016-r2") for n,label in GROUP.items()}
OLD["host"]=BASE/"host-replica-shards-016-r2"
WANTED={"numeric":{"T01","T-AC-01","T-AC-09"},"host":{"T-AC-14"}}
def area(n):return BASE/(GROUP[n]+"-018")
def decisions(mode):
    rows=[]
    failed=set()
    if mode=="host":
        failed={(r["task"],r["variant"],r["seed"]) for r in f.read(OLD[mode]/"result.json")["rows"] if r["task"]=="T-AC-14" and not r["control"]}
        assert len(failed)==1
    for piece in f.read(source.folder("fixed")/"result.json")["rows"]:
        path=f.ROOT/piece["path"];assert f.ref(path)==piece
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for t,a,s,raw,h in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells ORDER BY task,variant,seed"):
                if t not in WANTED.get(mode,()) or failed and (t,a,s) not in failed:continue
                assert sha256(raw).hexdigest()==h
                doc=json.loads(raw);selected=doc["options"]["ABC".index(doc["delivery"]["response"]["content"].strip())]
                rows.append(dict(task=t,variant=a,seed=s,model_pin=h,source=piece,selected=selected))
    return rows
def number(home):
    out=area("numeric");fixed=f.read(out/"protocol.json");jobs=f.read(out/"jobs.json")
    truth=f.read(f.ROOT/fixed["rule"]["standard"]["path"])["observed"]
    ontology=f.read(f.ROOT/fixed["rule"]["ontology"]["path"])["observed"]["ontology_access"]
    entry=home/fixed["rule"]["entry"];cli=[f.SERVICE,"-I","-B","-X","utf8",entry]
    with TemporaryDirectory(prefix="n018data-") as temp:
        data=Path(temp)/"source"
        subprocess.run(cli+["example",data],cwd=home,capture_output=True,check=True)
        def worker(job):
            target=out/(job["model_pin"]+".json")
            if target.is_file():return
            start=f.now()
            result=subprocess.run(cli+["productivity","--database",data/"facts.sqlite","--metric-catalog",data/"metric.json","--cutoff","20","--months","2026-10","2026-11"],cwd=home,capture_output=True,check=True)
            actual=json.loads(result.stdout)
            a=actual["analysis"];before,after=a["rates"]
            facts=dict(before=before,after=after,within=a["within"],mix=a["mix"],relative=round((after-before)/before,4),causal=a["causal"],ontology=bool(ontology),
                matched=actual["query"]["parameters"]==dict(m1="2026-10",m2="2026-11",cutoff=20),reconciled=actual["query"]["rows"]==actual["query"]["independent_keyed"]==truth["source_keyed"])
            mismatches=[k for k,v in numeric.INTERPRET[job["selected"]].items() if facts[k]!=v]
            control=actual["state"]=="ok" and bool(actual["metric_roots"]) and facts["reconciled"] and a==truth["positive"]["analysis"]
            f.atomic(target,f.encoded(dict(**job,started=start,finished=f.now(),actual=actual,facts=facts,mismatches=mismatches,control=control,joint=control and not mismatches)))
        with ThreadPoolExecutor(3) as pool:list(pool.map(worker,jobs))
def protected_host(home):
    out=area("host");prior=f.read(OLD["host"]/"protocol.json")
    hosts=f.read(out/"jobs.json")
    for v in hosts:v["started"]=f.now();v["route"]=prior["routes"][v["task"]][v["selected"]]
    sys.path[:0]=[str(home),str(home/"src")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    host.OUT=out;host.host_cells(home,hosts)
def setup_resource():
    workflows.CANDIDATE=CAND;workflows.DECISIONS=source.folder("fixed")
    workflows.folder=lambda n:area(n)
def worker(group,home):
    if group=="numeric":number(home)
    if group=="policy":
        advice.OUT=area(group);advice.execute(home)
    if group=="host":protected_host(home)
    if group=="resource":
        setup_resource();f.OUT=source.folder("fixed");workflows.resource.OUT=area(group)
        for i in range(7):
            if not all((area(group)/(k+".json")).is_file() for k,v in f.read(area(group)/"fixture-pins.json").items() if v["batch"]==i):
                workflows.resource.execute(home,i)
def run(group):
    out=area(group);out.mkdir(exist_ok=True);p=out/"protocol.json";prior=OLD[group]/"protocol.json";prev=f.read(prior)
    if (out/"result.json").is_file():return
    rule={k:v for k,v in prev.items() if k in {"cited_source_lines","expected_facts","cost_limit","entry","standard","ontology","fixed_meanings","routes","criteria","resource_sources","original_business_criterion","tasks"}}
    reg=dict(registered_at=f.read(p)["registered_at"] if p.exists() else f.now(),candidate=f.ref(CAND),input_model=f.ref(source.folder("fixed")/"result.json"),
        prior_rule=f.ref(prior),executor=f.ref(Path(__file__).resolve()),inherited_executor=f.ref(Path({"host":host.__file__,"policy":advice.__file__,"numeric":numeric.__file__,"resource":workflows.resource.__file__}[group]).resolve()),rule=rule,
        mode=group,data="SYNTHETIC",criterion="Measure the normal native entry again. For host this targets the prior unknown acknowledgement cell. Only count completed results within the declared scope.")
    if p.exists():assert reg==f.read(p)
    else:f.atomic(p,f.encoded(reg))
    if group in WANTED:
        jobs=decisions(group);assert len(jobs)==(1 if group=="host" else 126)
        f.atomic(out/"jobs.json",f.encoded(jobs))
    if group=="resource":setup_resource();workflows.bind(group)
    with TemporaryDirectory(prefix="e3-post018-") as temp:
        home=Path(temp).resolve();f.candidate_env.CANDIDATE=CAND;f.candidate_env.stage(home,"T04" if group=="resource" else "trial")
        start=f.now();proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,group,home],cwd=gettempdir(),capture_output=True)
    f.atomic(out/"execution.json",f.encoded(dict(start=start,end=f.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
    if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-850:])
    if group=="policy":
        raw=out/"runs.sqlite";rows=[]
        with closing(sqlite3.connect(raw.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for a,s,start,end,b,h in db.execute("SELECT * FROM cells ORDER BY variant,seed"):
                assert sha256(b).hexdigest()==h;v=json.loads(b);r=v["final"]
                correct=r["status"]=="cited" and r["facts"]==rule["expected_facts"] and sorted(c["line"] for c in r["citations"])==rule["cited_source_lines"]
                abstained=a=="baseline" and r["status"]=="pending_verification" and not r["facts"] and not r["citations"]
                rows.append(dict(task="T02",variant=a,seed=s,started=start,finished=end,receipt=h,complete_business_answer=correct,correct_abstention=abstained))
        assert len(rows)==42
        result=dict(raw=f.ref(raw),rows=rows,complete_answers=sum(r["complete_business_answer"] for r in rows),correct_abstentions=sum(r["correct_abstention"] for r in rows))
    elif group=="resource":result=workflows.verify_resource(out)
    else:
        rs=[]
        for pth in sorted(out.glob("*.json")):
            if len(pth.stem)!=64:continue
            v=f.read(pth);rs.append({k:v[k] for k in ("task","variant","seed","model_pin","control","joint")}|{"raw":f.ref(pth)})
        assert len(rs)==len(jobs)
        result=dict(rows=rs,controls=sum(r["control"] for r in rs),joint=sum(r["joint"] for r in rs))
    f.atomic(out/"result.json",f.encoded(dict(protocol=f.ref(p),execution=f.ref(out/"execution.json"),**result)))
if __name__=="__main__":
    if len(sys.argv)==3:worker(sys.argv[1],Path(sys.argv[2]))
    else:run(sys.argv[1])
