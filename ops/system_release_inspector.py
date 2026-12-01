"""Rerun the frozen inspector workload after reference launcher component changes."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory,gettempdir
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths,SERVICE
from system_inspector import TESTS,DATA
sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
import candidate_env

ARCH=BASE/"inspector/run-001"
SELF=Path(__file__).resolve()

def run(ver,attempt):
    release,pkg=paths(ver)
    out=release/"inspector"/attempt;out.mkdir(parents=True)
    before=read(ARCH/"protocol.json")
    pins=[ref(ARCH/"registered"/(n+".py")) for n in (*TESTS,"system_inspector_channels")]
    assert all(p in before["registered_tools"] for p in pins) and ref(DATA)==before["dataset"]
    save(out/"protocol.json",dict(revision="CR-F2-005",candidate=ref(pkg),node="W11-U04",registered_at=now(),
        impact=ref(release/"impact.json"),expected={"U04":before["expected"]},original=ref(ARCH/"protocol.json"),driver=ref(SELF),
        raw_inputs=[ref(DATA)],entrypoints=[ref(SELF),*pins],isolation=before["isolation"]))
    reg=ref(out/"protocol.json");start=now();save(out/"start.json",dict(registered=reg,candidate=ref(pkg),started_at=start))
    folder=out/"U04";folder.mkdir()
    with TemporaryDirectory(prefix="u04version-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
        for name in TESTS:
            dest=home/f"tests/ui/{name}.py";dest.parent.mkdir(exist_ok=True,parents=True)
            assert not dest.exists();shutil.copyfile(ARCH/"registered"/dest.name,dest)
        ui=home/"tests/ui";product=home/"_observed";channels=folder/"channels";channels.mkdir()
        longtmp=str(Path(gettempdir()).resolve());env={**os.environ,"TMP":longtmp,"TEMP":longtmp}
        def call(tag,*command):
            p=subprocess.run([SERVICE,"-I","-B","-X","utf8",*command],env=env,cwd=ROOT,capture_output=True,timeout=600)
            (folder/(tag+".log")).write_bytes(p.stdout+p.stderr);return p.returncode
        def primary():
            status=call("primary",ui/"context_inspector.py",product,sys.executable)
            if product.exists():shutil.copytree(product,folder/"primary")
            if status:return status
            return call("fresh",ui/"review_context_inspector.py",folder/"fresh",product/"manifest.json")
        funcs={"primary_fresh":primary,"delta":lambda:call("delta",ui/"context_inspector_deltas.py",folder/"delta"),
            "channels":lambda:call("channels",ARCH/"registered/system_inspector_channels.py",home,channels,sys.executable)}
        with ThreadPoolExecutor(2) as pool:
            jobs={k:pool.submit(f) for k,f in funcs.items()};codes={k:v.result() for k,v in jobs.items()}
    result={}
    if not any(codes.values()):
        manifest=read(folder/"primary/manifest.json");fresh=read(folder/"fresh/review.json")["checks"]
        parity=read(channels/"api-cli-parity.json");delta=read(folder/"delta/observations.json")["native_deltas"]
        roles={k:sum(map(len,v.get("pages",[]))) for k,v in parity.items()}
        assert manifest["all_passed"] and all(fresh.values()) and roles==before["expected"]["roles"]
        assert delta==dict(previous=1,current=2,added=0,removed=1,replaced=1)
        result=dict(primary=manifest["checks"],secondary=len(fresh),roles=roles,deltas=delta)
    save(folder/"end.json",dict(started_at=start,ended_at=now(),state="OBSERVED" if result else "ERROR",candidate=ref(pkg),registration=reg,
        summary=result,processes=codes,files=[ref(p) for p in sorted(folder.rglob("*")) if p.is_file()]))
    assert result,codes

if __name__=="__main__":run(*sys.argv[1:3])

