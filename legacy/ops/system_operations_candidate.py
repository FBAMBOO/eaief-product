"""Repeat the fixed 013 protocol for a later single-component candidate."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_operations_retest as retest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build","freeze","run","worker"])
    parser.add_argument("args", nargs="+")
    args = parser.parse_args()
    if args.action == "worker":
        phase,mode,work,dest,port=args.args
        version = Path(dest).resolve().parents[1].name
    else:
        version, = args.args
    if not version.isdigit() or len(version)!=3 or int(version)<15:
        raise ValueError("Expected a three-digit operations candidate starting at 015")
    trial = retest.trial
    retest.VERSION = version
    trial.OUT = retest.ORIGIN.parent / version
    trial.ZIP = trial.OUT / "candidate/EAIEF-REF.zip"
    trial.SCRIPT = Path(__file__).resolve()
    if args.action == "worker":
        trial.worker(phase,mode,Path(work),Path(dest),int(port))
    elif args.action == "build":
        sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
        from build import build
        trial.OUT.mkdir(parents=True,exist_ok=True)
        build(trial.ZIP.parent, retest.ORIGINAL_ZIP, ["ops/deploy/manager.py"])
    elif args.action == "freeze":
        path = trial.OUT / "protocol.json"
        if not path.exists():
            trial.save(path,trial.protocol())
        assert trial.read(path)==trial.protocol()
        print(trial.ref(path))
    else:
        trial.execute()
