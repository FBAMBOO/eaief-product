"""Exercise both production workspace integrity modes and ordinary native host on staged 035."""
from datetime import datetime,timezone
from hashlib import sha256
from importlib.util import module_from_spec,spec_from_file_location
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_installed_reference_host_034 as common
from verify_system_install_receipts_029 import LOCK,WS
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/'remediation-035/installed-host'
ZIP=OUT.parent/'release-035/candidate/EAIEF-REF.zip'
SELF=Path(__file__).resolve()
common.AREA,common.ZIP,common.SELF=AREA,ZIP,SELF


def inspect_workspace(home,reviewed):
    spec=spec_from_file_location('installed_035_workspace',home/WS)
    ws=module_from_spec(spec);spec.loader.exec_module(ws)
    opened=[]
    def audit(event,args):
        if event=='open' and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(home):opened.append(p.relative_to(home).as_posix())
    sys.addaudithook(audit)
    ws.check_base(reviewed=reviewed)
    observed=list(opened)
    with ZipFile(ZIP) as z:
        archived=set(z.namelist())
    measured={p:sha256((home/p).read_bytes()).hexdigest() for p in sorted(set(observed)&archived)}
    return immutable(AREA/f'workspace-{int(reviewed)}.json',dict(candidate=ref(ZIP),registration=ref(AREA/'workspace-registration.json'),
        reviewed=reviewed,workspace=WS,opened=observed,observed_archive_sha256=measured,passed=True))


def normalize_windows(hook):
    def normalize(event,args):
        if event=='subprocess.Popen' and args[0] is None:
            argv=shlex.split(args[1],posix=False) if isinstance(args[1],str) else args[1]
            args=(str(argv[0]).strip('"'),*args[1:])
        hook(event,args)
    return normalize


def run():
    assert ref(ZIP)['sha256']=='45688ce1ad9672a448157696d232335709adc358e992f4e423d841bdc570e9c1'
    p=AREA/'workspace-registration.json'
    immutable(p,dict(registered_at=read(p)['registered_at'] if p.exists() else datetime.now(timezone.utc).isoformat(),
        candidate=ref(ZIP),program=ref(SELF),ordinary_host_driver=ref(Path(common.__file__).resolve()),workspace=WS,
        method='Independently stage the package. In separate fresh interpreters invoke its real check_base(reviewed=True/False). Capture actual local open events and hash every observed archive member after the run. Independently repeat original 034 native host and literal echo checks using the installed 035 member.'))
    with TemporaryDirectory(prefix='eaief-035-checked-',ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();common.candidate_env.CANDIDATE=ZIP;common.candidate_env.stage(home,'trial')
        for selected in (1,0):
            if (AREA/f'workspace-{selected}.json').exists():continue
            with (AREA/f'workspace-{selected}.log').open('ab') as log:
                subprocess.run([common.SERVICE,'-I','-B','-X','utf8',SELF,'workspace',home,str(selected)],cwd=home,stdout=log,stderr=log,check=True)
    return common.run()


if __name__=='__main__':
    if sys.argv[1:2]==['workspace']:inspect_workspace(Path(sys.argv[2]).resolve(),bool(int(sys.argv[3])))
    elif sys.argv[1:2]==['worker']:
        original=sys.addaudithook;sys.addaudithook=lambda hook:original(normalize_windows(hook))
        common.worker(Path(sys.argv[2]).resolve())
    else:print(run())
