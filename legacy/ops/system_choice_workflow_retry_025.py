"""Retry the registered native operations from a Windows working directory traversable by initdb."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_choice_workflows_025 as original
from system_evaluation_choices import candidate_env


def retry(group):
    parent = original.OUT / group
    failed = [original.ref(p) for p in sorted(parent.glob("attempt-*/failure.json"))]
    assert failed and not list(parent.glob("attempt-*/execution.json"))
    folder = parent / ("attempt-%03d" % (len(list(parent.glob("attempt-*"))) + 1))
    folder.mkdir()
    reg = parent / "protocol.json"
    (folder/"protocol.json").write_bytes(reg.read_bytes())
    correction = folder / "retry.json"
    original.save(correction,dict(registered_at=original.now(), prior=original.ref(reg), failures=failed,
        driver=original.ref(Path(__file__).resolve()), inherited=original.ref(original.HERE),
        cwd_diagnostic=original.ref(original.OLD/"numeric-advice-024/recovery-002/cwd-probe.json"),
        target="Launch the same native executor by absolute path from local TEMP. Keep original input and oracle."))
    start = original.now()
    try:
        with TemporaryDirectory(prefix="eaief-025-retry-",ignore_cleanup_errors=True) as temp:
            home = Path(temp).resolve() / "app"
            home.mkdir()
            candidate_env.CANDIDATE = original.ZIP
            candidate_env.stage(home,"T04" if group=="resource" else "trial")
            proc = subprocess.run([original.SERVICE,"-I","-B","-X","utf8",original.HERE,"child",group,home,folder,sys.executable],
                                  cwd=Path(gettempdir()).resolve(),capture_output=True)
            (folder/"worker.log").write_bytes(proc.stdout+proc.stderr)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode("utf8","replace")[-1200:])
        files=[original.ref(p) for p in sorted(folder.rglob("*")) if p.is_file()]
        original.save(folder/"execution.json",dict(candidate=original.ref(original.ZIP),registration=original.ref(reg),
            recovery=original.ref(correction),model_inputs=[original.ref(original.PANEL/"result.json")],
            started_at=start,ended_at=original.now(),raw=files))
    except Exception as exc:
        original.save(folder/"failure.json",dict(candidate=original.ref(original.ZIP),started_at=start,ended_at=original.now(),error=str(exc)))
        raise


if __name__=="__main__":
    retry(sys.argv[1])
