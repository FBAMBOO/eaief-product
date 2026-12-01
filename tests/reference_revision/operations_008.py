"""Run the unchanged registered WAL/FULL workload against the new controller package."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from operations_retest import prior, wal_worker


if __name__ == "__main__":
    prior.FOLDER = prior.OUT / "operations-wal-008"
    prior.native_worker = wal_worker
    prior.run()
