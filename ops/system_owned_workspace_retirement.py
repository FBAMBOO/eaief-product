"""Reapply the lifecycle observer using Windows read-only-file handling for the synthetic git checkout."""
from pathlib import Path
import os
import shutil
import stat
import sys
from tempfile import gettempdir
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_owned_restart_observer as observation

def retire(path):
    target=Path(path).resolve()
    parent=target.parent
    assert target.name=="same" and parent.name.startswith("retirement-host-") and parent.parent==Path(gettempdir()).resolve()
    def clear_readonly(fn,raw,error):
        child=Path(raw).resolve();assert child.is_relative_to(target)
        if (getattr(error,"winerror",None)!=5 or not child.exists() or
                not child.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY):raise error
        os.chmod(child,stat.S_IWRITE)
        fn(child)
    shutil.rmtree(target,onexc=clear_readonly)
if __name__=="__main__":
    observation.SELF=Path(__file__).resolve()
    observation.shutil=SimpleNamespace(rmtree=retire)
    if sys.argv[1]=="worker":observation.worker(Path(sys.argv[2]),Path(sys.argv[3]))
    else:observation.run(*sys.argv[1:])

