"""Publish the original thirty synthetic report watermarks from the formally selected package."""
from datetime import datetime, timezone
from pathlib import Path
import os
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT, OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent / "remediation-037/node-work/report-delta"
NATIVE = AREA / "publisher/native"
FIXTURE = ROOT / "evidence/reference-revision/20261130/admission/w08-platform-004/fixture.json"
DRIVER = ROOT / "tests/reference_revision/report_lifecycle.py"
TEMP = (Path(os.environ["LOCALAPPDATA"]) / "Temp").resolve()
SERVICE = TEMP / "e3q11a/service/python.exe"
LAKE = TEMP / "ei2integration-lake/Scripts/python.exe"


def now():
    return datetime.now(timezone.utc).isoformat()


def main():
    pub = NATIVE.parent
    pub.mkdir(parents=True, exist_ok=True)
    registration = pub / "registration.json"
    if registration.exists():
        reg = ref(registration)
        plan = read(registration)
    else:
        ledger = read(OUT.parent / "dispatch/current.json")["ledger"]
        active = read(checked(ledger))
        assert active["nodes"]["S-SCOPE-W08-T03"]["state"] == "AUTO_ADMITTED"
        plan = dict(registered_at=now(), ledger=ledger, candidate=active["reference_candidate"], dataset=ref(FIXTURE),
            driver=ref(Path(__file__).resolve()), publisher=ref(DRIVER), environment="isolated synthetic",
            rule="Republish six five-watermark groups using real product dbt, RDL, signers, subscription and receiver. Persist 66 received workbooks, source mirrors, signed release journals, native actor/operation bindings and 30 rollbacks for a separate local Delta Lake format trial.")
        reg = immutable(registration, plan)
    assert plan["publisher"] == ref(DRIVER) and plan["candidate"] == ref(OUT.parent / "release-024/candidate/EAIEF-REF.zip")
    end = pub / "end.json"
    if end.exists():
        previous = read(end)
        assert previous["registration"] == reg
        for pin in previous["raw"]:
            checked(pin)
        return ref(end)
    env = dict(os.environ, TEMP=str(TEMP), TMP=str(TEMP), EAIEF_REPORT_REFERENCE_BUILD=str(checked(plan["candidate"])),
               DBT_SEND_ANONYMOUS_USAGE_STATS="false", DO_NOT_TRACK="1", PYTHONUTF8="1")
    started = now()
    with (pub / "stdout.log").open("xb") as log:
        cmd = [SERVICE, "-I", "-B", "-X", "utf8", DRIVER, NATIVE, Path(sys.executable)]
        subprocess.run(cmd, check=True, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=1100)
    groups = sorted(NATIVE.glob("group-*"))
    assert len(groups) == 6
    raw = [ref(group / name) for group in groups for name in ("events.json", "recipient.sqlite", "native.zip")]
    return immutable(end, dict(registration=reg, candidate=plan["candidate"], started_at=started, ended_at=now(), raw=raw))


if __name__ == "__main__":
    print(main())
