"""Repeat the two original matrix regimes on release 024, using the frozen workers and answers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as matrix
from reference_dispatch import content
f=matrix.fixed
ROOT=matrix.BASE
PKG=ROOT.parent/"release-024/candidate/EAIEF-REF.zip"


def folder(mode):
    return ROOT/("decision-matrix-"+mode+"-024")


def register():
    for mode in matrix.MODES:
        out=folder(mode);out.mkdir(exist_ok=True)
        previous=ROOT/("decision-matrix-"+mode+"-018")/"protocol.json"
        plan=f.read(previous);reg=out/"protocol.json"
        plan.update(candidate=f.ref(PKG),driver=f.ref(Path(__file__).resolve()),parent_protocol=f.ref(previous),
            scope="Existing CR-F2-005 synthetic isolated scope on current sealed 024. Same licensed native GGUF, actual source database and 24 tasks × 14 variants × 3 seeds. These are actual new observations; previous 018 marks and results are held separately.",
            release_impact=f.ref(ROOT.parent/"release-024/impact.json"),
            budget_concurrency="Four native workers total across both modes. Run fixed and free sequentially; finish policy-purpose-024 single native worker before launching this matrix.",
            registered_at=f.read(reg)["registered_at"] if reg.exists() else f.now())
        for k in ("worker","arm_builder","standard","population","synthetic_sources","preexisting_key","runtime_environment"):
            content(plan[k])
        if reg.exists():assert f.read(reg)==plan
        else:f.atomic(reg,f.encoded(plan))


def run():
    register()
    assert (ROOT/"policy-purpose-024/end.json").is_file(),"active native policy trial must finish before four workers start"
    matrix.folder=folder;f.candidate_env.CANDIDATE=PKG
    with TemporaryDirectory(prefix="eaief-m024-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();f.candidate_env.stage(home,"trial")
        for mode in matrix.MODES:
            if (folder(mode)/"result.json").exists():continue
            def start(index):
                cmd=[f.SERVICE,"-I","-B","-X","utf8",__file__,mode,home,str(index)]
                r=subprocess.run(cmd,cwd=home,capture_output=True)
                if r.returncode:
                    dest=folder(mode)/(f"failure-{index}-"+f.now().replace(":","-")+".log")
                    dest.write_bytes(r.stdout+r.stderr)
                    raise RuntimeError(str(dest))
            with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(start,range(4)))
            matrix.summarize(mode)


if __name__=="__main__":
    if len(sys.argv)==4:
        matrix.folder=folder
        matrix.run_worker(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]))
    elif sys.argv[1]=="register":register()
    else:run()
