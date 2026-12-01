"""Retry the identical registered experiment with a stdlib-only worker clock."""
from datetime import datetime,timezone
from pathlib import Path
import sys
from types import ModuleType

sys.path.insert(0,str(Path(__file__).resolve().parent))
if sys.argv[1:2]==['worker']:
    # Only now() from the independent sealing tool was imported. Its optional
    # Windows-DPAPI library is absent from the isolated, model-only runtime.
    clock=ModuleType('verify_system_policy_seal')
    clock.now=lambda:datetime.now(timezone.utc).isoformat()
    sys.modules[clock.__name__]=clock
import system_native_context_slot_033 as experiment

previous=experiment.AREA
experiment.AREA=previous.parent/'attempt-002'
experiment.SELF=Path(__file__).resolve()

if __name__=='__main__':
    if sys.argv[1:2]==['worker']:experiment.worker(Path(sys.argv[2]).resolve(),int(sys.argv[3]))
    else:
        original=experiment.ref(previous/'registration.json')
        assert experiment.read(experiment.checked(original))['program']==experiment.ref(Path(experiment.__file__))
        experiment.immutable(experiment.AREA/'retry.json',dict(original=original,
            error=experiment.ref(previous/'1024.log'),program=experiment.ref(experiment.SELF),
            change='Isolated runner clock imports only the standard library. Initial worker stopped during import, before staging any model requests. Same selection and resource profiles.'))
        print(experiment.run())
