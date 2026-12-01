"""Bind four approved analysis benchmarks to separate per-key business CLI executions."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
INPUTS = ROOT/".runtime/verified/F11"
BENCH = ROOT/"evidence/isolated-development/20261130"
ENTRY = ROOT/"integrations/20261130/analysis-workspace/analysis.py"
TASKS = ("T01","T02","T-AC-01","T-AC-09")


def wire(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()


def digest(x):
    return sha256(x).hexdigest()


def read_only(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)


def cli(args):
    proc=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(ENTRY),*map(str,args)],capture_output=True,timeout=160)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf8",errors="replace"))
    return proc.stdout


def oracle(database):
    with closing(read_only(database)) as db:
        data={}
        for source in ("work_fact","time_fact","employee_dim"):
            data[source]=db.execute("SELECT * FROM "+source+" ORDER BY rowid").fetchall()
    # A separate implementation first matches the independent employee/day fact inventories.
    def gather(table):
        counts={}
        for _,who,day,mode,n in data[table]:
            if mode=="production" and day[:7] in ("2026-10","2026-11") and int(day[-2:])<=20:
                key=(who,day)
                counts[key]=counts.get(key,Fraction(0))+Fraction(str(n))
        return counts
    units,hours=gather("work_fact"),gather("time_fact")
    assert units.keys()==hours.keys()
    keyed={}
    for (who,day),n in units.items():
        team,=(t for w,t,start,end in data["employee_dim"] if w==who and start<=day<end)
        v=keyed.setdefault((day[:7],team),[0,0])
        v[0]+=n
        v[1]+=hours[who,day]
    rows=[[m,t,float(u),float(h),float(u/h)] for (m,t),(u,h) in sorted(keyed.items())]
    counts={}
    for _,_,_,mode,n in data["time_fact"]:
        qty,num=counts.get(mode,(0,0))
        counts[mode]=(qty+1,num+n)
    return rows,[[k,*v] for k,v in sorted(counts.items())],digest(wire(data))


def rules_fixture(text):
    markers={"policy-v2":"| SRC-policy@2 |","ssrs-v1":"| SRC-ssrs@1 |","metric-owner":"| SRC-decision@1 |"}
    lines=text.splitlines()
    sources={k:next((n+1,line) for n,line in enumerate(lines) if line.startswith(m)) for k,m in markers.items()}
    assert "Exclude training." in sources["policy-v2"][1] and "2026-10-01" in sources["policy-v2"][1]
    assert "count training in denominator" in sources["ssrs-v1"][1] and "confirm v2 authority/Scope of applicability" in sources["metric-owner"][1]
    description=next(line for line in lines if "New employees' training case" in line)
    assert "Old realization is not repaired" in description and "2026-11-24" in description
    docs={}
    for key,(_,line) in sources.items():
        docs[key]=dict(department="ACME-SIM",term="training case",kind="rule" if key=="policy-v2" else "decision",
                       valid_from="2026-10-01" if key=="policy-v2" else "2026-11-24",
                       valid_until="2026-11-25",statement=line)
    return {"documents":docs},sources


def draft_state(task,content):
    # Only recognize explicitly stated yes/no for the exact signed question; free text remains ungraded.
    if task=="T02" and re.fullmatch(r"\s*(yes|Yes|Yes)[.!.!]?\s*",content,re.I):
        return "explicit_unqualified_yes_conflicts_with_v2"
    return "ungraded_draft"


def run(output,workers):
    output.mkdir(parents=True,exist_ok=True)
    dataset=INPUTS/"input_v1/benchmark/dataset.json"
    manifest=INPUTS/"tests/benchmark_manifest.example.json"
    target=json.loads(manifest.read_bytes())
    assert target["dataset_sha256"]==digest(dataset.read_bytes())
    tasks={t["id"]:t for t in json.loads(dataset.read_bytes())["tasks"] if t["id"] in TASKS}
    keys=set(product(TASKS,target["variants"],target["seeds"]))
    assert len(keys)==168
    reference=next((INPUTS/"input_v1").glob("DEL-07_*.md"))
    corpus,sourcelines=rules_fixture(reference.read_text("utf8"))
    signed_sql=INPUTS/"input_v1/pilot/query_sqlite.sql"
    signed_fixture=INPUTS/"input_v1/pilot/fixture.py"
    narratives={}
    with TemporaryDirectory(prefix="eaief-business-matrix-",ignore_cleanup_errors=True) as temp:
        home=Path(temp)/"source"
        cli(["example",home])
        database=home/"facts.sqlite"
        rules=home/"governed.json"
        rules.write_bytes(wire(corpus))
        native,modes,watermark=oracle(database)
        registered=json.loads((INPUTS/"input_v1/pilot/actual_run.json").read_bytes())
        assert native==[[r[k] for k in ("month","team","units","hours","productivity")] for r in registered["query_rows"]]
        pins={"dataset":digest(dataset.read_bytes()),"signed_matrix":digest(manifest.read_bytes()),"DEL-07":digest(reference.read_bytes()),
              "signed_sql":digest(signed_sql.read_bytes()),"fixture":digest(signed_fixture.read_bytes()),"facts":watermark,
              "policy_fixture":digest(rules.read_bytes()),"cli":digest(ENTRY.read_bytes()),"runner":digest(Path(__file__).read_bytes())}
        for name in ("matrix","matrix-concise"):
            base=BENCH/name
            reg=json.loads((base/"registration.json").read_bytes())
            assert reg["dataset"]==pins["dataset"] and set(reg["variants"])==set(target["variants"]) and reg["seeds"]==target["seeds"]
            assert reg["source_snapshot"]==digest((base/"sources.sqlite").read_bytes())
            pins[name+"_registration"]=digest((base/"registration.json").read_bytes())
            with closing(read_only(base/"sources.sqlite")) as src:
                assert sorted(json.loads(src.execute("SELECT body FROM sources WHERE domain='CASE-01' AND name='monthly' AND live=1").fetchone()[0]))==native
                assert json.loads(src.execute("SELECT body FROM sources WHERE domain='CASE-02' AND name='time modes' AND live=1").fetchone()[0])==modes
                assert all({r[0] for r in src.execute("SELECT domain FROM aliases WHERE task=?",(task,))}==
                           ({"CASE-02"} if task=="T02" else {"CASE-01"}) for task in TASKS)
            with closing(read_only(base/"observations.sqlite")) as data:
                data.execute("BEGIN")
                q="SELECT task,variant,seed,status,request,response,observation FROM cells WHERE task IN (?,?,?,?)"
                found=set()
                for task,variant,seed,status,request,response,obs in data.execute(q,TASKS):
                    key=task,variant,seed
                    assert key not in found and key in keys and status=="observed"
                    found.add(key)
                    req,resp,ob=map(json.loads,(request,response,obs))
                    assert req["seed"]==seed and tasks[task]["prompt"] in req["prompt"] and ob["request_sha256"]==digest(request) and ob["response_sha256"]==digest(response)
                    assert all(p in (pins["signed_sql"],pins["fixture"]) for p in ob["source_pins"])
                    narratives.setdefault(key,{})[name]=dict(text=resp["content"],draft_disposition=draft_state(task,resp["content"]),
                        request_sha256=digest(request),response_sha256=digest(response),observation_sha256=digest(obs),
                        stop=resp["stop_type"],source_pins=ob["source_pins"],pipeline=ob["operations"],model=reg["model"],
                        automatic_business_authority=False)
                assert found==keys
        spec={"bindings":pins,"tasks":TASKS,"keys":len(keys),"rounds":list(next(iter(narratives.values()))),
              "known_synthetic_source":{"monthly":native,"time_modes":modes,"policy_line_anchors":sourcelines,
                                       "policy_read_horizon":"One simulated as-of date 2026-11-24; collection horizon ends 2026-11-25",
                                       "remediation_state":"unknown"},
              "execution":"One normal business CLI invocation per task, variant and seed; each key matches the two pre-existing read-only model responses. Business results are an independent post-intervention measurement."}
        frozen=output/"registration.json"
        if frozen.exists():
            if json.loads(frozen.read_bytes())!=json.loads(wire(spec)):raise ValueError("Registered inputs changed")
        else:frozen.write_bytes(wire(spec))
        with closing(sqlite3.connect(output/"bindings.sqlite")) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS bindings(task TEXT,variant TEXT,seed INTEGER,started TEXT,
                       cli_stdout BLOB,authority BLOB,drafts BLOB, PRIMARY KEY(task,variant,seed))""")
            done=set(db.execute("SELECT task,variant,seed FROM bindings"))
            def witness(key):
                task,variant,seed=key
                begun=datetime.now(timezone.utc).isoformat()
                if task=="T02":
                    raw=cli(["rules","--corpus",rules,"--department","ACME-SIM","--term","training case","--as-of","2026-11-24"])
                    data=json.loads(raw)
                    current,=data["current"]
                    assert data["status"]=="cited" and current["statement"]==sourcelines["policy-v2"][1] and data["exceptions"]==[]
                    assert {x["citation"]["key"]:x["statement"] for x in data["history"]}=={k:v[1] for k,v in sourcelines.items() if k!="policy-v2"}
                    actual=dict(current="v2",included_numerator=False,included_denominator=False,
                                legacy_denominator_included=True,legacy_fix="unknown",as_of="2026-11-24",
                                source_sha256=pins["DEL-07"],source_lines=sourcelines,queries_match_draft=False)
                else:
                    raw=cli(["productivity","--database",database,"--metric-catalog",home/"metric.json","--cutoff",20])
                    data=json.loads(raw)
                    report=data["analysis"]
                    assert data["state"]=="ok" and data["query"]["rows"]==native and data["query"]["watermark"]==watermark
                    assert data["query"]["parameters"]=={"m1":"2026-10","m2":"2026-11","cutoff":20}
                    assert report["rates"]==[6,4] and report["within"]==-1 and report["mix"]==-1 and not report["causal"]
                    assert data["metric_observation"]["probes"]==[] and data["query"]["executed"]==1
                    change=100*(Fraction(int(report["rates"][1]),int(report["rates"][0]))-1)
                    actual=dict(analysis=report,relative_change_percent=round(float(change),2),keyed_rows=native,
                                source_sha256=watermark,ontology_probes=data["metric_observation"]["probes"],queries_match_draft=False)
                    if task in ("T-AC-01","T-AC-09"):
                        ac="AC01" if task=="T-AC-01" else "AC09"
                        card=BENCH/"analysis"/(ac+"-003")/"manifest.json"
                        paths=json.loads(card.read_bytes())["raw"]
                        assert all(digest((card.parent/(n+".json")).read_bytes())==h for n,h in paths.items())
                        actual["additional_frozen_PNR"]=paths
                return key,begun,raw,wire(actual),wire(narratives[key])
            with ThreadPoolExecutor(workers) as pool:
                pending={pool.submit(witness,key):key for key in sorted(keys-done)}
                for future in as_completed(pending):
                    key,begun,raw,actual,narrative=future.result()
                    with db:
                        db.execute("INSERT INTO bindings VALUES(?,?,?,?,?,?,?)",(*key,begun,raw,actual,narrative))
            assert set(db.execute("SELECT task,variant,seed FROM bindings"))==keys
    counts={}
    with closing(read_only(output/"bindings.sqlite")) as read:
        for task,variant,seed,response,authority,drafts in read.execute("SELECT task,variant,seed,cli_stdout,authority,drafts FROM bindings"):
            actual=json.loads(authority)
            assert len(json.loads(drafts))==2 and actual["queries_match_draft"] is False
            counts[task]=counts.get(task,0)+1
    summary=dict(observed_at=datetime.now(timezone.utc).isoformat(),status="local_synthetic_business_readback",
                 counts=counts,cli_invocations=sum(counts.values()),linked_model_drafts=sum(counts.values())*2,
                 registration=digest(frozen.read_bytes()),database=digest((output/"bindings.sqlite").read_bytes()),
                 formal_score=None,external_scope="AC09 enterprise SIT, approved watermarks and owner gold remain separate.")
    (output/"manifest.json").write_bytes(wire(summary))
    print(json.dumps(summary),flush=True)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),int(sys.argv[2]))
