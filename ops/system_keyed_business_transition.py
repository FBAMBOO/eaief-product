"""Measure the original 018 numeric, resource and temporal proposals on an installed successor."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_post_018 as earlier
from reference_dispatch import ref, read as read_pin, content
from system_keyed_reference_reads import measure

f = earlier.f
RUN = earlier.BASE.parent


def execute(group, home, output, batch=None):
    if group == "numeric":
        earlier.area = lambda name: output
        earlier.number(home)
    elif group == "catalog":
        measure(home, output, "catalog")
    else:
        assert group == "resource" and batch is not None
        f.OUT = earlier.source.folder("fixed")
        earlier.workflows.resource.OUT = output
        earlier.workflows.resource.execute(home, int(batch))


def run(release, group):
    install = ref(RUN/"review"/("installed-reference-"+release+".json"))
    candidate = read_pin(install)["candidate"]
    previous = earlier.BASE/("keyed-reads-018/catalog/run-001" if group == "catalog" else earlier.GROUP[group]+"-018")
    output = RUN/("release-"+release)/("business-"+group+"-018-inputs")/"run-001"
    output.mkdir(parents=True,exist_ok=True)
    if (output/"end.json").exists():
        for item in f.read(output/"end.json")["raw"]:
            content(item)
        return
    protocol = ref(previous/"protocol.json")
    prior = read_pin(protocol)
    filename = "fixture-pins.json" if group == "resource" else "jobs.json"
    original = ref(previous/filename)
    inputs = f.read(previous/filename)
    if group == "catalog":
        inputs = [r for r in inputs if r["task"] == "T-AC-04"]
        f.atomic(output/filename,f.encoded(inputs))
    else:
        shutil.copyfile(previous/filename,output/filename)
    count = 126 if group == "numeric" else 42
    assert len(inputs) == count
    date = f.now()
    plan = dict(prior, registered_at=date, candidate=candidate, installation=install, model_candidate=prior["candidate"],
                original_protocol=protocol, original_input=original, inputs=ref(output/filename),
                driver=ref(Path(__file__).resolve()), measurements=count)
    path = output/"protocol.json"
    if path.exists():
        plan["registered_at"]=f.read(path)["registered_at"]
        assert f.read(path)==plan
    else:
        f.atomic(path,f.encoded(plan))
    start=f.now()
    with TemporaryDirectory(prefix="eaief-keyed-transition-") as temp:
        home=Path(temp).resolve()
        f.candidate_env.CANDIDATE=f.ROOT/candidate["path"]
        f.candidate_env.stage(home,"T04" if group=="resource" else "trial")
        def invoke(batch):
            args=[f.SERVICE,"-I","-B","-X","utf8",__file__,"worker",group,home,output]
            if batch is not None:
                args.append(str(batch))
            result=subprocess.run(args,cwd=home,capture_output=True)
            if result.returncode:
                dest=output/("failure-"+str(batch)+"-"+f.now().replace(":","-")+".log")
                dest.write_bytes(result.stdout+result.stderr)
                result.check_returncode()
        if group=="resource":
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(invoke,sorted({v["batch"] for v in inputs.values()})))
        else:
            invoke(None)
    if group=="catalog":
        rows=f.read(output/"observations.json")
        raw=[ref(output/"observations.json")]
    elif group=="resource":
        raw=[ref(output/(k+".json")) for k in sorted(inputs)]
        rows=earlier.workflows.verify_resource(output)["rows"]
    else:
        raw=[ref(output/(r["model_pin"]+".json")) for r in inputs]
        rows=[read_pin(pin) for pin in raw]
    assert len({(r["variant"],r["seed"],r.get("task","T04")) for r in rows})==len(rows)==count
    f.atomic(output/"end.json",f.encoded(dict(registration=ref(path),candidate=candidate,started_at=start,ended_at=f.now(),
                                               raw=raw,measurements=count)))


if __name__=="__main__":
    if sys.argv[1]=="worker":
        execute(sys.argv[2],Path(sys.argv[3]),Path(sys.argv[4]),*sys.argv[5:])
    else:
        run(sys.argv[1],sys.argv[2])
