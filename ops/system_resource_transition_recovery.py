"""Complete missing resource observations on fresh ordinary sessions under a separate registration."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_keyed_business_transition import RUN, f
from system_dispatch import frozen_file, encoded
from reference_dispatch import ref, read
import system_evaluation_post_018 as native


def run(base):
    initial=ref(base/"protocol.json")
    p=read(initial)
    fixture=read(p["inputs"])
    existing={k:ref(base/(k+".json")) for k in sorted(fixture) if (base/(k+".json")).exists()}
    failures=[ref(path) for path in sorted(base.glob("failure-*.log"))]
    assert failures and 0<len(existing)<len(fixture)==42
    out=base/"continuation-001"
    out.mkdir(exist_ok=False)
    missing=sorted(fixture.keys()-existing.keys())
    batches={k:(missing.index(k)//2 if k in missing else -1) for k in fixture}
    inputs=frozen_file(out/"fixture-pins.json",encoded({k:dict(v,batch=batches[k]) for k,v in fixture.items()}))
    registration=frozen_file(out/"protocol.json",encoded(dict(candidate=p["candidate"],original=initial,
        registered_at=f.now(),observed=existing,initial_errors=failures,missing=missing,inputs=inputs,
        runner=ref(Path(__file__).resolve()),native_runner=p["inherited_executor"],
        criterion="Retain original observations and every error. Replay missing keys only with the same selections, source pins and ordinary credentials. Up to two keys per fresh source instance. A subsequent error remains a failure.")))
    start=f.now()
    with TemporaryDirectory(prefix="eaief-resource-retry-") as temp:
        home=Path(temp).resolve()
        f.candidate_env.CANDIDATE=f.ROOT/p["candidate"]["path"]
        f.candidate_env.stage(home,"T04")
        def batch(i):
            start_at=f.now()
            res=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,"worker",home,out,str(i)],cwd=home,capture_output=True)
            return frozen_file(out/(f"batch-{i}.json"),encoded(dict(started_at=start_at,ended_at=f.now(),code=res.returncode,
                keys=[k for k in missing if batches[k]==i],stderr=res.stderr.decode("utf8","replace"))))
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(batch,sorted(set(batches.values())-{-1})))
    stop=f.now()
    new={k:ref(out/(k+".json")) for k in missing if (out/(k+".json")).exists()}
    recovery=frozen_file(out/"end.json",encoded(dict(registration=registration,started_at=start,ended_at=stop,
        attempts=results,observed=new,missing=sorted(set(missing)-new.keys()))))
    for key,pin in new.items():
        frozen_file(base/(key+".json"),(f.ROOT/pin["path"]).read_bytes())
    receipts=[ref(base/(k+".json")) for k in fixture if (base/(k+".json")).exists()]
    first=min(read(pin)["started"] for pin in existing.values())
    frozen_file(base/"end.json",encoded(dict(registration=initial,candidate=p["candidate"],started_at=first,ended_at=stop,
        measurements=len(receipts),first_attempt_completed=len(existing),first_attempt_errors=failures,
        recovered_measurements=len(new),missing=sorted(fixture.keys()-existing.keys()-new.keys()),
        raw=receipts+failures+[registration,recovery]+results)))
    print(len(existing),len(new),len(receipts))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        native.f.OUT=native.source.folder("fixed")
        native.workflows.resource.OUT=Path(sys.argv[3])
        native.workflows.resource.execute(Path(sys.argv[2]),int(sys.argv[4]))
    else:
        run(RUN/"release-021/business-resource-018-inputs/run-001")
