"""Re-execute the current policy, context and host observations with original scope."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_matrix_retest_024 as current
import system_evaluation_budget_context_shards as context
import system_evaluation_host_replica_shards as host
import system_evaluation_advice as policy
from system_evaluation_policy_blind import once
f=current.f
B=current.ROOT
HERE=Path(__file__).resolve()
GROUPS={"context":("T-AC-08",B/"budget-context-shards-018","W12-B14"),
        "host":("T-AC-14",B/"host-bound-018","W12-B20"),"policy":("T02",B/"t02-release-018","W12-B02")}


def area(g):return B/(g+"-native-024")


def register(g):
    task,previous,card=GROUPS[g];out=area(g);out.mkdir(exist_ok=True)
    prior=f.read(previous/"protocol.json")
    routes={"context":context.TASKS,"host":host.TASKS}
    if g=="policy":rule={k:v for k,v in prior["rule"].items() if k in ("cited_source_lines","expected_facts","cost_limit","standard")}
    else:
        gold=next(u for u in f.read(f.DATA)["tasks"] if u["id"]==task)
        rule=dict(routes=dict(zip((gold["expected"],*f.FOILS[task]),routes[g][task])),standard=f.ref(f.DATA))
    files={"context":Path(context.__file__),"host":Path(host.__file__),"policy":Path(policy.__file__)}
    plan=dict(registered_at=f.now(),candidate=f.ref(current.PKG),driver=f.ref(HERE),inherited_executor=f.ref(files[g].resolve()),
        prior=f.ref(previous/"protocol.json"),matrix_protocol=f.ref(current.folder("fixed")/"protocol.json"),
        case=task,card=card,rule=rule,scope=("An independent set of 42 native 024 policy/advice exchanges for T02, with original trusted knowledge object and citation lines; score separately from the matrix letters." if g=="policy" else
            "Snapshot all 42 committed native fixed-budget 024 model rows for this original card. Preserve each complete raw object and SHA with a live database locator, then pass the original selected text and same release for real native postconditions."),
        constraints="No additional outbound platform. The B02 model runs outside the four matrix model workers. The B14 tokenizer and B20 host fixture use the already selected 024 native answer. Retain every failure and denominator.")
    p=out/"protocol.json"
    if p.exists():plan["registered_at"]=f.read(p)["registered_at"];assert plan==f.read(p)
    else:once(p,plan)


def snapshot(g):
    out=area(g);tasks=GROUPS[g][0];raws=[];jobs=[]
    for dbpath in sorted(current.folder("fixed").glob("worker-*.sqlite")):
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
            for t,a,s,start,end,raw,h in db.execute("SELECT * FROM cells WHERE task=? ORDER BY variant,seed",(tasks,)):
                assert sha256(raw).hexdigest()==h
                row=json.loads(raw);resp=row["delivery"];selected=row["options"]["ABC".index(resp["response"]["content"].strip())]
                assert resp["body_sha256"]==row["receipt"]["sha256"] and row["receipt"]["body"]["seed"]==s
                raws.append(dict(task=t,variant=a,seed=s,model_pin=h,native_raw_utf8=raw.decode("utf8"),locator=dbpath.relative_to(f.ROOT).as_posix(),started=start,ended=end))
                jobs.append(dict(task=t,variant=a,seed=s,model_pin=h,selected=selected,route=f.read(out/"protocol.json")["rule"]["routes"][selected]))
    expected={(a,s) for a in f.read(f.SPEC)["variants"] for s in f.read(f.SPEC)["seeds"]}
    if len(jobs)!=42 or {(j["variant"],j["seed"]) for j in jobs}!=expected:
        raise RuntimeError(f"Committed {tasks} native rows: {len(jobs)}/42")
    path=out/"current-native-inputs.json.gz"
    payload=gzip.compress(json.dumps(raws,ensure_ascii=False,separators=(",",":")).encode(),mtime=0)
    if path.exists():assert path.read_bytes()==payload
    else:path.write_bytes(payload)
    for j in jobs:j["source"]=f.ref(path)
    p=out/"jobs.json"
    if p.exists():assert f.read(p)==jobs
    else:once(p,jobs)


def run(g):
    register(g);out=area(g)
    if (out/"result.json").exists():return
    if g!="policy":snapshot(g)
    with TemporaryDirectory(prefix="eaief-curbiz-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();f.candidate_env.CANDIDATE=current.PKG;f.candidate_env.stage(home,"trial")
        started=f.now()
        proc=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",HERE,"child",g,home],cwd=home,capture_output=True)
        log=dict(started=started,finished=f.now(),returncode=proc.returncode,stderr=proc.stderr.decode("utf8","replace"),stdout=proc.stdout.decode("utf8","replace"))
        if proc.returncode:
            f.atomic(out/("failure-"+started.replace(":","-")+".json"),f.encoded(log));raise RuntimeError(log["stderr"][-850:])
        once(out/"window.json",log)
    rows=[]
    if g=="policy":
        standards=f.read(out/"protocol.json")["rule"]
        with closing(sqlite3.connect((out/"runs.sqlite").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for a,s,start,end,raw,h in db.execute("SELECT * FROM cells ORDER BY variant,seed"):
                assert sha256(raw).hexdigest()==h;d=json.loads(raw);final=d["final"]
                ok=final["status"]=="cited" and final["facts"]==standards["expected_facts"] and sorted(c["line"] for c in final["citations"])==standards["cited_source_lines"]
                safe=a=="baseline" and final["status"]=="pending_verification" and not final["facts"] and not final["citations"]
                rows.append(dict(task="T02",variant=a,seed=s,receipt=h,complete_business_answer=ok,correct_abstention=safe))
        counts=dict(complete_answers=sum(i["complete_business_answer"] for i in rows),correct_abstentions=sum(i["correct_abstention"] for i in rows),raw=f.ref(out/"runs.sqlite"))
    else:
        for job in f.read(out/"jobs.json"):
            path=out/(job["model_pin"]+".json");v=f.read(path)
            assert all(v[k]==job[k] for k in ("task","variant","seed","selected","route","model_pin"))
            rows.append({k:v[k] for k in ("task","variant","seed","model_pin","control","joint")}|dict(raw=f.ref(path)))
        counts=dict(controls=sum(i["control"] for i in rows),joint=sum(i["joint"] for i in rows),jobs=f.ref(out/"jobs.json"),model=f.ref(out/"current-native-inputs.json.gz"))
    assert len({(i["variant"],i["seed"]) for i in rows})==len(rows)==42
    once(out/"result.json",dict(candidate=f.ref(current.PKG),protocol=f.ref(out/"protocol.json"),window=f.ref(out/"window.json"),rows=rows,counts=counts))


def child(g,home):
    out=area(g)
    if g=="policy":policy.OUT=out;policy.execute(home);return
    sys.path[:0]=[str(home),str(home/"src")]
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    jobs=f.read(out/"jobs.json")
    pending=lambda:[dict(j,started=f.now()) for j in jobs if not (out/(j["model_pin"]+".json")).exists()]
    if g=="host":host.OUT=out;host.host_cells(home,pending())
    else:
        context.OUT=out;context.source_rows=lambda _out,_lane:iter(pending())
        context.operate(home,0)


if __name__=="__main__":
    if sys.argv[1]=="register":
        for x in GROUPS:register(x)
    elif sys.argv[1]=="child":child(sys.argv[2],Path(sys.argv[3]))
    else:run(sys.argv[1])
