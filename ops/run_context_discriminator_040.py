"""Run the registered worker unchanged by deferring its registration-only desktop import."""
import ast
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import ZIP,trial
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=trial.BASE/"remediation-040/context-metadata"
SELF=Path(__file__).resolve()


def derived(source):
    line="from verify_system_original_quality_025 import load\n"
    assert source.count(line)==1 and source.count("def register():\n")==1
    fixed=source.replace(line,"").replace("def register():\n","def register():\n    "+line)
    def worker(value):
        return ast.dump(next(n for n in ast.parse(value).body if getattr(n,"name",None)=="run"),include_attributes=False)
    assert worker(source)==worker(fixed)
    return fixed


if __name__=="__main__":
    registration=ref(BASE/"registration.json")
    original=checked(read(checked(registration))["program"])
    fixed=derived(original.read_text("utf8"))
    audit=BASE/"runtime-registration.json"
    if sys.argv[1:2]==["worker"]:
        meta=read(audit)
        assert meta["program"]==ref(SELF) and meta["registration"]==registration and meta["derived_source_sha256"]==sha256(fixed.encode()).hexdigest()
        env=dict(__name__="registered_probe",__file__=str(original))
        exec(compile(fixed,str(original),"exec"),env)
        print(env["run"](Path(sys.argv[2]).resolve()))
    else:
        assert audit.exists() or not list((BASE/"observations").glob("*.json"))
        attempt=immutable(audit,dict(registered_at=read(audit)["registered_at"] if audit.exists() else trial.stamp(),
            registration=registration,program=ref(SELF),derived_source_sha256=sha256(fixed.encode()).hexdigest(),
            change="The service Python lacks win32crypt imported transitively by registration-only load(). Defer this import to register(); observed worker AST is byte-for-byte equivalent. Initial attempt exited before any cases or model calls."))
        sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
        import candidate_env
        with TemporaryDirectory(prefix="eaief-meta-package-040-",ignore_cleanup_errors=True) as tmp:
            home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
            subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home],cwd=home,check=True)
        print(immutable(BASE/"runtime-end.json",dict(registration=attempt,original=registration,result=ref(BASE/"end.json"))))
