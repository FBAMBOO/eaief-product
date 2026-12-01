"""Provide the external Python client driver that is omitted from the distribution."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
import run_mcp_interop_037 as trial

RUN=trial.RUN/"retry-001"
DRIVER=Path("tests/agent/mcp_driver.py")


def main():
    from verify_system_reuse import checked,ref
    from verify_system_root_causes_025 import immutable
    from zipfile import ZipFile
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    RUN.mkdir(parents=True,exist_ok=True)
    first=ref(trial.RUN/"registration.json")
    initial=trial.read(checked(first))
    initial_error=ref(trial.RUN/"worker.log")
    assert b"mcp_driver.py" in checked(initial_error).read_bytes()
    with ZipFile(checked(initial["candidate"])) as package:
        assert DRIVER.as_posix() not in package.namelist()
        assert "adapters/agent/reference/mcp_server.py" in package.namelist()
    planfile=RUN/"registration.json"
    plan=immutable(planfile,dict(initial,initial=first,initial_error=initial_error,driver=ref(SELF),session_driver=initial["driver"],
        registered_at=trial.read(planfile)["registered_at"] if planfile.exists() else trial.now(),
        external_test_client=ref(trial.ROOT/DRIVER)))
    end=RUN/"end.json"
    if end.exists():
        old=trial.read(end)
        assert old["registration"]==plan
        for item in old["raw"]:
            checked(item)
        return ref(end)
    start=trial.now()
    with TemporaryDirectory(prefix="eaief-mcp-037-retry-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve()
        candidate_env.CANDIDATE=checked(initial["candidate"])
        candidate_env.stage(home,"trial")
        (home/DRIVER).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(trial.ROOT/DRIVER,home/DRIVER)
        result=subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"child",home],cwd=home,
            env=dict(os.environ,TEMP=str(trial.TEMP),TMP=str(trial.TEMP)),capture_output=True,timeout=380)
        (RUN/"worker.log").write_bytes(result.stdout+result.stderr)
        result.check_returncode()
    return immutable(end,dict(registration=plan,started_at=start,ended_at=trial.now(),
                              raw=[ref(RUN/name) for name in ("native.json","recipient.sqlite","worker.log")]))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:
        trial.RUN=RUN
        trial.execute(Path(sys.argv[2]))
    else:
        print(main())
