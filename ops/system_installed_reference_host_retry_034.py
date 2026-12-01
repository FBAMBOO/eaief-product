"""Run the unchanged host smoke with Windows Popen audit argument normalization."""
from pathlib import Path
import shlex
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_installed_reference_host_034 as core

original_area=core.AREA
core.AREA=original_area.parent/'installed-host-retry'
core.SELF=Path(__file__).resolve()

if __name__=='__main__':
    if sys.argv[1:2]==['worker']:
        add_hook=sys.addaudithook
        def observe_windows(hook):
            def normalize(event,args):
                if event=='subprocess.Popen' and args[0] is None:
                    argv=shlex.split(args[1],posix=False) if isinstance(args[1],str) else args[1]
                    args=(str(argv[0]).strip('"'),*args[1:])
                hook(event,args)
            add_hook(normalize)
        sys.addaudithook=observe_windows
        core.worker(Path(sys.argv[2]).resolve())
    else:
        previous=core.ref(original_area/'registration.json')
        assert core.read(core.checked(previous))['runner']==core.ref(Path(core.__file__))
        core.immutable(core.AREA/'retry.json',dict(prior=previous,prior_failure=core.ref(original_area/'worker.log'),runner=core.ref(core.SELF),
          change='Windows subprocess.Popen audit can have None as the executable argument; normalize its actual first command-line argument for the process observer. Original worker stopped on the first tokenizer invocation before any model inference or product observation.'))
        print(core.run())
