"""Qualify the unmodified registered native retention workload on a later concrete release."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_audit_retention as study
from system_trace_release import paths
if __name__=="__main__":
    version,attempt=sys.argv[1:]
    study.NEW,study.PKG=paths(version)
    study.run(version,attempt)

