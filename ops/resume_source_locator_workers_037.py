"""Bind the corrected answer-file guard and resume an experiment interrupted before inference."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study_source_locator_037 as study
from verify_system_root_causes_025 import immutable
from verify_system_reuse import ref,read,checked

SELF=Path(__file__).resolve()
PATCH=study.AREA/"corrected-original-worker.py"
CHANGE=study.AREA/"worker-path-correction.json"


def register():
    original=Path(study.__file__).resolve()
    old=original.read_bytes()
    before=b'trial.ROOT[p["path"]]';after=b'(trial.ROOT/p["path"])'
    assert old.count(before)==1
    if not PATCH.exists():PATCH.write_bytes(old.replace(before,after))
    assert PATCH.read_bytes()==old.replace(before,after)
    plan=ref(study.AREA/"registration.json")
    assert read(checked(plan))["program"]==ref(original)
    if not CHANGE.exists():
        assert not list(study.AREA.glob("*-native/*.json"))
        failures=[]
        for i in range(3):
            data=(study.AREA/f"worker-{i}.log").read_bytes()
            assert b"object is not subscriptable" in data
            witness=study.AREA/f"path-error-{i}.log"
            witness.write_bytes(data);failures.append(ref(witness))
        immutable(CHANGE,dict(driver=ref(SELF),original_program=ref(original),corrected_worker=ref(PATCH),
            previous_recovery=ref(study.AREA/"worker-interpreter.json"),registered_at=study.trial.stamp(),
            registration=plan,original_calls=0,failures=failures,scope="Correct Path joining for the answer-file access guard before worker use. Model, inputs, seed, budgets, interventions, scorer and admission criteria unchanged."))
    return checked(plan)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        change=read(CHANGE);assert change["driver"]==ref(SELF)
        path=checked(change["corrected_worker"])
        ns={"__name__":"sealed_locator_worker","__file__":study.__file__}
        exec(compile(path.read_bytes(),str(path),"exec"),ns)
        ns["worker"](Path(sys.argv[2]),int(sys.argv[3]))
    else:
        study.register=register;study.SELF=SELF;study.trial.SERVICE=sys.executable
        print(study.run())
