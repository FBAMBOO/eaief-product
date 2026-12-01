"""Replay the original 84 delivered engineering proposals through the 030 legacy public adapter."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_engineering_cells as engine
from system_release_025 import ROOT, now, paths, ref, save

BASE = ROOT/"evidence/system-revision/005"
ORIGINAL = BASE/"remediation-025/quality/workflows/engineering/attempt-002"
OUT = BASE/"remediation-030/engineering-compatibility"


def run():
    _, candidate = paths("030")
    complete = OUT/"execution.json"
    if complete.exists():
        return ref(complete)
    attempt = OUT/("attempt-%03d" % (len(list(OUT.glob("attempt-*")))+1))
    raw = attempt/"engine"
    raw.mkdir(parents=True)
    inputs = raw/"model-inputs.json"
    source_inputs = ORIGINAL/"engine/model-inputs.json"
    inputs.write_bytes(source_inputs.read_bytes())
    registration = raw/"protocol.json"
    save(registration,dict(registered_at=now(), candidate=ref(candidate), execution_candidate=ref(candidate),
         model_inputs=ref(inputs), original_inputs=ref(source_inputs), original=ref(ORIGINAL/"execution.json"),
         driver=ref(Path(__file__).resolve()), executor=ref(Path(engine.__file__)), routes=engine.ROUTES,
         previous_failures=[ref(p) for p in sorted(OUT.glob("attempt-*/failure.json"))],
         design="Keep all 84 delivered 025 proposals for T03 and T-AC-10, rerun the ordinary unchanged calling convention on 030. Compare per-key routes, refusals, native recipient readback and both workbook versions."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    temp = Path(gettempdir()).resolve()
    start = now()
    with TemporaryDirectory(prefix="eaief030eng-",ignore_cleanup_errors=True) as tmp:
        work = Path(tmp).resolve()
        home = work/"app"
        home.mkdir()
        candidate_env.CANDIDATE = candidate
        candidate_env.stage(home,"trial")
        process = subprocess.run([engine.SERVICE,"-I","-B","-X","utf8",engine.__file__,"child",home,raw,work,sys.executable],
                                 cwd=temp,capture_output=True,timeout=1500)
        (attempt/"worker.log").write_bytes(process.stdout+process.stderr)
    end = dict(started_at=start,ended_at=now(),exit=process.returncode,candidate=ref(candidate),registration=ref(registration),
               files=[ref(path) for path in sorted(attempt.rglob("*")) if path.is_file()])
    save(complete if not process.returncode else attempt/"failure.json",end)
    process.check_returncode()
    return ref(complete)


if __name__ == "__main__":
    print(run())
