"""Send the qualified reference Delta files to an isolated, persistent DFS protocol emulator."""
from hashlib import file_digest
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

sys.path.insert(0,str(Path(__file__).resolve().parent))
from supply_onelake_protocol_042 import AREA,ASSETS
from run_codex_mcp_039 import mounted, now, ASSETS as RUNTIME
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()
PRIOR=OUT.parent/"remediation-037/node-work/report-delta"


def run(attempt):
    assert len(attempt)==3 and attempt.isdigit()
    out=AREA/attempt
    out.mkdir(parents=True,exist_ok=True)
    if (out/"end.json").exists():return ref(out/"end.json")
    supply=ref(AREA/"supply.json")
    for name,subject in read(checked(supply))["components"].items():
        with (ASSETS/name).open("rb") as f:assert file_digest(f,"sha256").hexdigest()==subject["binary_sha256"]
    runtime=read(OUT.parent/"remediation-039/codex-mcp/run/001/registration.json")["components"]["runtime.tgz"]
    with (RUNTIME/"runtime.tgz").open("rb") as f:assert file_digest(f,"sha256").hexdigest()==runtime
    reference=ref(PRIOR/"independent-review.json");baseline=read(checked(reference))
    table=(PRIOR/"receiver/tables").resolve()
    with TemporaryDirectory(prefix="eaief-dfs-files-") as tmp:
        inputs=Path(tmp).resolve()/"tables.zip"
        physical=read(checked(baseline["execution"]))["physical_files"]
        with ZipFile(inputs,"x",compression=ZIP_DEFLATED) as archive:
            for item in physical:
                target=checked(item)
                archive.write(target,target.relative_to(table).as_posix())
        assert len(physical)==102
        guest=SELF.with_name("onelake_protocol_guest_042.py");jail=guest.with_suffix(".sh")
        plan=immutable(out/"registration.json",dict(registered=now(),program=ref(SELF),guest=ref(guest),jail=ref(jail),
            verifier=ref(SELF.with_name("verify_onelake_protocol_042.py")),prior=reference,inputs=physical,
            supply=supply,runtime_sha256=runtime,criterion="After an OS process restart and fresh local OAuth token, every read must return the submitted bytes. Reconstruct all 66 committed Delta table versions, 30 changing watermarks, 30 rollbacks and 132 key/value observations. Hosted services are separate qualifications."))
        start=now()
        params=["wsl","-d","docker-desktop","--","unshare","-m","-n","-p","-i","-u","-f","--kill-child","sh",
                *map(mounted,[jail,RUNTIME/"runtime.tgz",ASSETS,inputs,guest,out])]
        r=subprocess.run(params,capture_output=True,timeout=170)
        (out/"worker.log").write_bytes(r.stdout+r.stderr)
    raw=[ref(p) for p in sorted(out.iterdir()) if p.name!="registration.json"]
    return immutable(out/"end.json",dict(registration=plan,started=start,finished=now(),code=r.returncode,raw=raw))


if __name__=="__main__":print(run(sys.argv[1]))
