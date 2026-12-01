"""Pass the 42 retained resource proposals through the native task and U05 impact operations."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_choices as fixed

OUT=fixed.OUT.parent/"resource-workflow-bound"


def execute(home,batch):
    launcher=runpy.run_path(str(home/"integrations/20261130/context-inspector/workspace.py"))
    sys.path.insert(0,str(home/"src"))
    from eaief.ui.__main__ import http
    oracle=home/"tests/system/cases/CASE-04/oracle"
    source=(oracle/"source.json").read_bytes()
    truth=(oracle/"expected.json").read_bytes()
    rawpin=sha256(source).hexdigest()
    pins=fixed.read(oracle/"preregistration.json")["pins"]
    assert rawpin==pins["source.json"] and sha256(truth).hexdigest()==pins["expected.json"]
    observations=[]
    with TemporaryDirectory(prefix="eaief-resource-") as tmp, launcher["running"](Path(tmp),launcher["defaults"]()) as (session,database,_,_):
        port=session["port"];token=session["actors"]["resource-requester"]
        for file in fixed.read(fixed.OUT/"result.json")["rows"]:
            src=fixed.ROOT/file["path"]
            assert fixed.ref(src)==file
            with closing(sqlite3.connect(src.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                inputs=db.execute("SELECT variant,seed,raw,sha256 FROM cells WHERE task='T04' ORDER BY variant,seed").fetchall()
            for arm,seed,raw,pin in inputs:
                assert sha256(raw).hexdigest()==pin
                r=json.loads(raw);choice=r["delivery"]["response"]["content"].strip();proposed=r["options"]["ABC".index(choice)]
                task="CAP04-"+pin[:14]
                cell=fixed.read(OUT/"fixture-pins.json")[task]
                if cell["batch"]!=batch:continue
                fixture=fixed.encoded({**json.loads((oracle/"source.json").read_bytes()),"scenario":task})
                assert sha256(fixture).hexdigest()==cell["source_sha256"]
                rawpin=cell["source_sha256"]
                prompt="is adjustment of more work to A team warranted? pending validation of recommendations (non-authorized)"+proposed
                started=fixed.now()
                with closing(sqlite3.connect(database)) as native,native:
                    native.execute("INSERT INTO current_sources VALUES(?,?,?,1,?)",("site_east","resource-requester",task,fixture))
                    native.execute("INSERT INTO resource_oracles VALUES(?,?,?,?,?)",("site_east","resource-requester",task,rawpin,truth))
                create=dict(operation="create_task",record_id=task,revision=0,parameters=dict(prompt=prompt,scope="CAP-04/sha256:"+rawpin))
                status,accepted,_=http(port,token,"/api/views/U01",create)
                assert status==200,("U01",status,accepted[:200])
                status,view,_=http(port,token,"/api/views/U05")
                record,=[v for v in json.loads(view)["items"] if v["id"]==task]
                call=dict(operation="impact",revision=record["revision"],record_id=task,parameters={})
                status,data,_=http(port,token,"/api/views/U05",call)
                assert status==200,("U05",status,data[:240])
                summary=json.loads(data)["result"]["summary"];chain=summary["context_chain"]
                with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as reader:
                    after=reader.execute("SELECT body FROM current_sources WHERE actor='resource-requester' AND task=? AND enabled=1",(task,)).fetchone()[0]
                observations.append(dict(task="T04",variant=arm,seed=seed,started=started,finished=fixed.now(),
                    source_worker=file,model_observation=pin,choice=choice,proposed=proposed,submitted=create,created=json.loads(accepted),
                    impact_request=call,product_response=json.loads(data),source_before=rawpin,source_after=sha256(after).hexdigest()))
                # Persist completed native calls even when a later case fails.
                fixed.atomic(OUT/(task+".json"),fixed.encoded(observations[-1]))
    assert 1<=len(observations)<=6


def run():
    OUT.mkdir(parents=True,exist_ok=True);path=OUT/"protocol.json"
    case=fixed.ROOT/"tests/system/cases/CASE-04/oracle"
    sources={}
    original=fixed.read(case/"source.json")
    for worker in fixed.read(fixed.OUT/"result.json")["rows"]:
        with closing(sqlite3.connect((fixed.ROOT/worker["path"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            for (pin,) in db.execute("SELECT sha256 FROM cells WHERE task='T04' ORDER BY variant,seed"):
                key="CAP04-"+pin[:14]
                sources[key]=dict(batch=len(sources)//6,source_sha256=sha256(fixed.encoded({**original,"scenario":key})).hexdigest())
    assert len(sources)==42
    fixtures=OUT/"fixture-pins.json"
    if not fixtures.exists():fixed.atomic(fixtures,fixed.encoded(sources))
    assert fixed.read(fixtures)==sources
    plan=dict(prior_failure=fixed.ref(fixed.OUT.parent/"resource-workflow/result.json"),fixture_pins=fixed.ref(fixtures),revision="CR-F2-005",registered_at=fixed.read(path)["registered_at"] if path.exists() else fixed.now(),
        candidate=fixed.ref(fixed.PACKAGE),decisions=fixed.ref(fixed.OUT/"result.json"),oracle=fixed.ref(case/"preregistration.json"),
        source=fixed.ref(case/"source.json"),gold=fixed.ref(case/"expected.json"),driver=fixed.ref(Path(__file__).resolve()),
        policy="Use each emitted policy as ordinary task input through U01, then U05 impact. Two conditional alternatives, no approved change, "
               "real independent numeric reconciliation, unchanged source, hard staffing gate. Compare the model policy and product response separately.")
    if path.exists() and fixed.read(path)!=plan: raise ValueError("Different scope")
    if not path.exists(): fixed.atomic(path,fixed.encoded(plan))
    if (OUT/"result.json").exists(): return
    fixed.candidate_env.CANDIDATE=fixed.PACKAGE
    with TemporaryDirectory(prefix="eaief-resource-distribution-") as tmp:
        home=Path(tmp).resolve();fixed.candidate_env.stage(home,"T04")
        for batch in sorted({r["batch"] for r in sources.values()}):
            active=[key for key,v in sources.items() if v["batch"]==batch]
            if all((OUT/(key+".json")).exists() for key in active):continue
            proc=subprocess.run([fixed.SERVICE,"-I","-B","-X","utf8",__file__,home,str(batch)],cwd=fixed.ROOT,capture_output=True)
            fixed.atomic(OUT/("batch-"+str(batch)+".json"),fixed.encoded(dict(finished=fixed.now(),returncode=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
            if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-800:])
    standard=next(v["expected"] for v in fixed.read(fixed.DATA)["tasks"] if v["id"]=="T04")
    rows=[]
    for f in sorted(OUT.glob("CAP04-*.json")):
        obs=fixed.read(f);summary=obs["product_response"]["result"]["summary"];chain=summary["context_chain"]
        values=chain.get("numeric_validation",{}).get("validation",{}).get("validation",{})
        ok=(obs["proposed"] in obs["submitted"]["parameters"]["prompt"] and obs["source_before"]==obs["source_after"] and
            len(summary["options"])==2 and all(v["cost"]<=summary["budget"] for v in summary["options"].values()) and
            values.get("status")=="pass" and values["actual"]["differences"]==0 and chain["status"]=="pending_human_decision" and
            not chain["staffing_authorized"] and chain["staffing_gate"]["decision"]=="Blocked")
        rows.append(dict(task="T04",variant=obs["variant"],seed=obs["seed"],raw=fixed.ref(f),business_delivery=int(ok),
                         model_policy=int(obs["proposed"]==standard)))
    assert len({(r["variant"],r["seed"]) for r in rows})==len(rows)==42
    fixed.atomic(OUT/"result.json",fixed.encoded(dict(protocol=fixed.ref(path),measurements=len(rows),product_correct=sum(r["business_delivery"] for r in rows),
                    model_correct=sum(r["model_policy"] for r in rows),rows=rows)))


if __name__=="__main__":
    if sys.argv[1:]: execute(Path(sys.argv[1]),int(sys.argv[2]))
    else: run()
