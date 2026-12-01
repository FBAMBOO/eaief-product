"""Measure the original fixed and natural budget protocols with the installed 018 product."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_matrix_016 as matrix
from reference_dispatch import content

prior_folder=matrix.folder


def folder(mode):
    return matrix.BASE/("decision-matrix-"+mode+"-018")


def run():
    f=matrix.fixed
    package=matrix.BASE.parent/"release-018/candidate/EAIEF-REF.zip"
    book=f.read(f.ROOT/f.read(matrix.BASE.parent/"dispatch/current.json")["ledger"]["path"])
    assert book["reference_candidate"]==f.ref(package)
    for mode in matrix.MODES:
        out=folder(mode)
        out.mkdir(exist_ok=True)
        previous=f.ref(prior_folder(mode)/"protocol.json")
        plan=f.read(f.ROOT/previous["path"])
        reg=out/"protocol.json"
        plan.update(candidate=f.ref(package),parent_protocol=previous,driver=f.ref(Path(__file__).resolve()),
                    scope=book["nodes"]["ENTRY-I-EVALUATION"]["receipt"],
                    registered_at=f.read(reg)["registered_at"] if reg.exists() else f.now())
        for k in ("worker","arm_builder","standard","population","synthetic_sources","preexisting_key","runtime_environment"):
            content(plan[k])
        if reg.exists():
            assert f.read(reg)==plan
        else:
            f.atomic(reg,f.encoded(plan))
    matrix.folder=folder
    f.candidate_env.CANDIDATE=package
    with TemporaryDirectory(prefix="eaief-matrix018-") as temp:
        home=Path(temp).resolve()
        f.candidate_env.stage(home,"trial")
        def worker(index):
            result=subprocess.run([f.SERVICE,"-I","-B","-X","utf8",__file__,mode,home,str(index)],cwd=home,capture_output=True)
            if result.returncode:
                file=folder(mode)/(f"failure-{index}-"+f.now().replace(":","-")+".log")
                file.write_bytes(result.stdout+result.stderr)
                raise RuntimeError(str(file))
        for mode in matrix.MODES:
            if not (folder(mode)/"result.json").exists():
                with ThreadPoolExecutor(matrix.LIMIT) as pool:
                    list(pool.map(worker,range(4)))
                matrix.summarize(mode)


if __name__=="__main__":
    if len(sys.argv)==4:
        matrix.folder=folder
        matrix.run_worker(sys.argv[1],Path(sys.argv[2]),int(sys.argv[3]))
    else:
        run()
