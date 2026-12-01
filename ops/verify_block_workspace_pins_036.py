"""Exercise the packaged and workspace-local 036 choice pins in both real workspace selections."""
from hashlib import sha256
from importlib.util import module_from_spec,spec_from_file_location
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_025 import ROOT,LOCK,WS,CHOICES,paths,ref,now
from system_choice_operations_025 import trial
from verify_system_reuse import checked,read
from verify_system_root_causes_025 import immutable

REL,ZIP=paths("036");AREA=REL.parent/"remediation-036/workspace-selection"
HOST="tests/context/native_model.py"
BACKUP=Path(LOCK).with_name("reviewed_native_model.py").as_posix()
SELF=Path(__file__).resolve()


def worker(kind,home,reviewed):
    spec=spec_from_file_location("checked_workspace",home/WS);ws=module_from_spec(spec);spec.loader.exec_module(ws)
    opened=set()
    def audit(evt,args):
        if evt=="open" and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p.is_relative_to(home):opened.add(p.relative_to(home).as_posix())
    sys.addaudithook(audit);ws.check_base(reviewed=reviewed)
    actual=set(opened);host=BACKUP if kind=="installed" and reviewed else HOST
    assert actual.intersection({HOST,BACKUP})=={host} and LOCK in actual and (CHOICES in actual)==(not reviewed)
    files={f:sha256((home/f).read_bytes()).hexdigest() for f in actual if f in {HOST,BACKUP,LOCK,CHOICES}}
    return immutable(AREA/(kind+"-"+str(int(reviewed))+".json"),dict(registration=ref(AREA/"registration.json"),kind=kind,
        reviewed=reviewed,actual_host=host,verified_opens=files,passed=True))


def run():
    reg=AREA/"registration.json";impact=read(REL/"impact.json")
    immutable(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else now(),candidate=ref(ZIP),impact=ref(REL/"impact.json"),
        program=ref(SELF),scope="Independent fresh Python for each installed/local and reviewed/development pair. Record the actual component paths opened by check_base."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="pins036-",ignore_cleanup_errors=True) as tmp:
        place=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(place,"trial")
        pointers=[]
        for kind,home in (("installed",place),("workspace",ROOT)):
            for reviewed in (False,True):
                out=AREA/(kind+"-"+str(int(reviewed))+".json")
                if not out.exists():
                    subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",kind,home,str(int(reviewed))],cwd=home,check=True)
                obs=read(out);assert obs["registration"]==ref(reg) and obs["passed"]
                expected=impact["package_pins" if kind=="installed" else "workspace_pins"]
                assert obs["verified_opens"][LOCK]==expected[LOCK]
                assert obs["verified_opens"][obs["actual_host"]]==(impact["host_replacement"] if kind=="installed" and not reviewed else impact["reviewed_host_backup"])
                if not reviewed:assert obs["verified_opens"][CHOICES]==expected[CHOICES]==impact["product_sha256"]
                pointers.append(ref(out))
    return immutable(AREA/"independent-review.json",dict(registration=ref(reg),candidate=ref(ZIP),real_selections=pointers,passed=True))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(sys.argv[2],Path(sys.argv[3]).resolve(),bool(int(sys.argv[4])))
    else:print(run())
