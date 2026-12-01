"""Provision the local Temporal scratch directory for the immutable commit-boundary instrumentation."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_native_workflow_matrix as matrix

async def start_ready(jobs,host,out,engines):
    host.mkdir()
    return await selected(jobs,host,out,engines)

selected=matrix.dispatch
matrix.dispatch=start_ready

if __name__=="__main__":
    version,attempt,count=sys.argv[1:]
    base,_=matrix.paths(version)
    root=base/"native-workflow-matrix";root.mkdir(exist_ok=True)
    matrix.save(root/(attempt+"-launcher.json"),dict(registered_at=matrix.now(),launcher=matrix.ref(Path(__file__).resolve()),
        instrumentation=matrix.ref(matrix.SELF),worker=matrix.ref(matrix.CHILD),change="Create the user's private database directory before starting the loopback Temporal daemon."))
    matrix.SELF=Path(__file__).resolve()
    matrix.run(version,attempt,int(count))

