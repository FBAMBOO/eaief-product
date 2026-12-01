"""Resume the sealed experiment with the project Python that supplies its validator imports."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study_source_locator_037 as study
from verify_system_root_causes_025 import immutable
from verify_system_reuse import ref, read


def resume():
    path=study.AREA/"worker-interpreter.json"
    if not path.exists():
        assert not list(study.AREA.glob("*-native/*.json"))
        logs={}
        for lane in range(3):
            log=study.AREA/f"worker-{lane}.log"
            data=log.read_bytes()
            assert b"No module named 'win32crypt'" in data
            copy=study.AREA/f"initial-import-{lane}.log"
            copy.write_bytes(data)
            logs[str(lane)]=ref(copy)
        immutable(path,dict(program=ref(Path(__file__).resolve()),registration=ref(study.AREA/"registration.json"),
            original_worker=str(study.trial.SERVICE),retry_worker=sys.executable,registered_at=study.trial.stamp(),
            failed_before_model_calls=0,import_diagnostics=logs,change="Only the Python interpreter used to import the native worker changes."))
    assert read(path)["retry_worker"]==sys.executable
    study.trial.SERVICE=sys.executable
    return study.run()


if __name__=="__main__":print(resume())
