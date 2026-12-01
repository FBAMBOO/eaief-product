"""Build the single-component correction and repeat the frozen release-013 operations trial."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_operations as trial

ROOT = trial.ROOT
ORIGIN = trial.OUT / "protocol.json"
ORIGINAL_ZIP = trial.ZIP
VERSION = "014"
trial.OUT = trial.OUT / VERSION
trial.ZIP = trial.OUT / "candidate/EAIEF-REF.zip"
trial.SCRIPT = Path(__file__).resolve()
original_protocol = trial.protocol


def corrected_protocol():
    value = original_protocol()
    original = trial.read(ORIGIN)
    allowed = {"candidate", "runner"}
    assert {k for k in original if original[k] != value[k]} == allowed
    value.update(original_protocol=trial.ref(ORIGIN), workload_runner=original["runner"],
                 equivalent_workload_and_limits=True, version=VERSION)
    assert trial.ref(ROOT/original["runner"]["path"]) == original["runner"]
    return value


trial.protocol = corrected_protocol


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["build", "freeze", "run", "worker"])
    parser.add_argument("args",nargs="*")
    args=parser.parse_args()
    if args.action=="build":
        sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
        from build import build
        trial.OUT.mkdir(parents=True,exist_ok=True)
        build(trial.ZIP.parent, ORIGINAL_ZIP, ["ops/deploy/manager.py"])
    elif args.action=="freeze":
        path=trial.OUT/"protocol.json"
        if not path.exists():trial.save(path,corrected_protocol())
        assert trial.read(path)==corrected_protocol()
        print(trial.ref(path))
    elif args.action=="run":
        trial.execute()
    else:
        phase,mode,work,dest,port=args.args
        trial.worker(phase,mode,Path(work),Path(dest),int(port))
