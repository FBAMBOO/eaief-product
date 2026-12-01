"""Resume the registered 030 gate or verify the sealed result from the same entry point."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_overall_gate_030 as gate


if __name__=="__main__":
    registration=gate.AREA/"registration.json"
    if registration.exists():
        recorded=gate.read(registration)
        assert gate.trial.pin(Path(gate.__file__).resolve())==recorded["driver"]
        assert tuple(recorded["arms"])==tuple(gate.ARMS)
    # The frozen driver compares the saved JSON object during a resume; arrays reopen as lists.
    gate.ARMS=list(gate.ARMS)
    gate.run()
