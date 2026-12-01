"""Replay the original frozen AC10 SQL, RDL, release and rollback observations on a named candidate."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_release_018_compat as case
from system_trace_release import paths
if __name__=="__main__":
    case.RELEASE,case.PKG=paths(sys.argv[1]);case.ac10()

