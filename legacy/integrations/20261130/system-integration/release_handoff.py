"""Collect a reproducible M16 local release-rehearsal packet and replay a fresh extraction."""
from hashlib import sha256
from importlib.metadata import distribution
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED,ZipFile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
VER=ROOT/".runtime/verified"


def read(p):
    return json.loads(p.read_bytes())


def enc(obj):
    return json.dumps(obj,ensure_ascii=False,indent=2).encode()


def prepare(source,out):
    out.mkdir(parents=True,exist_ok=False)
    members={}
    def include(name,path):members[name]=path.read_bytes()
    for p in ["manager.py","profiles.json","schema.sql","README.md"]:include("ops/deploy/"+p,ROOT/"ops/deploy"/p)
    include("integrations/20261130/system-integration/operations.py",HERE/"operations.py")
    include("replay.py",HERE/"release_replay.py")
    for f in ["deploy-002/checks.json","deploy-002/observations.json","pg-restore/results.json","capacity/scale.json",
              "capacity/checks.json","capacity/manifest.json","graph/cells.json","knowledge-003/observations.json"]:
        include("observations/"+f,source/f)
    for f in ["E1/labs/integration/lock-r1/sbom.spdx.json","E2/reporting/results/package-notices.json",
              "E3/review/supply/native-and-notices.json","E3/supply/evidence/native/release-sources.json"]:
        include("baseline/"+f,VER/f)
    packages={}
    for n in ["cryptography","cffi","pycparser"]:
        d=distribution(n)
        notices=[]
        for file in d.files or []:
            if ".dist-info/licenses/" in str(file).replace("\\","/") or file.name.lower().startswith(("license","copying","notice")):
                name="notices/"+n+"/"+str(file).replace("\\","/")
                include(name,d.locate_file(file))
                notices.append(name)
        files=[f for f in d.files if f.name=="RECORD" and ".dist-info" in str(f)]
        packages[n]=dict(version=d.version,installed_wheel_record_sha256=sha256(d.locate_file(files[0]).read_bytes()).hexdigest(),licenses=notices)
    deploy=read(source/"deploy-002/observations.json")
    kg=read(source/"knowledge-003/observations.json")
    pg=read(source/"pg-restore/results.json")
    profiles=read(ROOT/"ops/deploy/profiles.json")
    matrix={}
    for name,config in profiles.items():
        actual=deploy[name]
        matrix[name]=dict(candidate=config,initial_revision_1=actual["revision_pins"][0],upgrade_revision_2=actual["revision_pins"][1],
                          rollback_revision_3=actual["revision_pins"][2],encrypted_snapshot=actual["backup"],local_restore_ms=actual["restore_ms"],
                          recovered_receipts=actual["receiver"],signed_SLO=None,go_live_authorization=None,site_and_window=None)
    ops=[("Lock candidate and authorized window","Chief of Operations / Issue Manager","version and component summary, site, region, target, and scope of operation"),
         ("Check candidate and use","Independent certifier / head of security","Original sources, SBOM, NOTICE, gap management and exceptions granted"),
         ("Backup before change and resume exercise","Backup / Restore","Independent failure domain, area constraint, Ledger and KMS recoverability, granted RPO/RTO"),
         ("Canary and controlled cut stream","Issue Manager / Operations Manager","monitoring, receiving party readback, signing delay, and fee limit"),
         ("Observation and regression","Duty Engineer / Release Manager","frozen previous version; isolate in case of exception, authorized confirmation of rollback and business compensation")]
    fields=[dict(action=action,required_roles=roles,evidence_needed=needed,named_owner=None,window=None,authorization=None) for action,roles,needed in ops]
    handoff=dict(environment="LOCAL_SIM",product_scope="M16 controller and four logical deployment settings",
                 local_observations=dict(native_pg_version=pg["tested_version"],native_pg_restore_ms=pg["native_restore_and_replay_ms"],
                                         eight_consumer_clear_max_ms=max(kg["clear_ms"].values()),capacity="observations/capacity/scale.json",
                                         graph="observations/graph/cells.json"),profiles=matrix,site_actions=fields,
                 termination=["Stops the change when the authorization expires or when the candidate changes the status/scope and records the current version.",
                              "Stop cutting and maintain isolated when canary receipt, source readback or monitoring is incomplete.",
                              "If the actual test exceeds the signed SLO, costs or restoration of the budget, the named person(s) will be notified and will return in the pre-authorized version.",
                              "When there are unresolved or irreversible business effects, fixed re-entry, independent readback and separate authorization for compensation."],
                 real_site_pending=["actual site and tenant, network and residency strategies","Signing a scene by scene SLO,RTO/RPO and budget",
                                    "site software material list, license, and vulnerability resolution review","Duty, business, approval, audit, and recovery roles",
                                    "Regional disaster preparedness/KMS/real alarm","Independent signature, change window and F5 decision-making"])
    members["handoff.json"]=enc(handoff)
    members["README.md"]=("""# EAIEF 4-Segregation Rerun

extract to an empty directory, using locally verified service Python Run the following commands. The new directory will be saved 64 branch assertions with four configurations’ original readback. Open handoff.json Can view each configuration initial, upgrade, rollback versions, recover measurements, candidates SLO, Fields to be filled and termination conditions on site.

```powershell
& (Join-Path $env:TEMP 'e3q11a/service/python.exe') -I -B -X utf8 .\\replay.py .\\my-run
```

all network sniffing and canary receptions are bound to the local loopback address. Current package needs a matching version Python,SQLite and inventory.json Dependency listed. Transferable artifact including M16 Controller source code, four logical configurations, replay procedure, source summary, baseline SBOM/NOTICE, Dependent Permits and Isolated Measurement. mirror registration, on-duty handover, and signature for the actual site SLO, On-site authorization and F5 Decision to be filled out by a named official.
""").encode()
    inventory=dict(runtime=dict(python=sys.version.split()[0],sqlite=sqlite3.sqlite_version,packages=packages),
                   files={n:sha256(b).hexdigest() for n,b in members.items()})
    members["inventory.json"]=enc(inventory)
    archive=out/"EAIEF-four-profiles-SIM.zip"
    with ZipFile(archive,"x",compression=ZIP_DEFLATED) as z:
        for name,blob in members.items():z.writestr(name,blob)
    with TemporaryDirectory(prefix="eaief-release-replay-") as tmp:
        extracted=Path(tmp)/"handoff"
        with ZipFile(archive) as z:
            assert z.testzip() is None
            z.extractall(extracted)
        subprocess.run([sys.executable,"-I","-B","-X","utf8",extracted/"replay.py",out/"replayed"],check=True)
    (out/"manifest.json").write_bytes(enc(dict(archive=archive.name,archive_sha256=sha256(archive.read_bytes()).hexdigest(),
                                                inventory=inventory,profiles=matrix,field_actions=fields,
                                                extracted_replay_assertions=64,formal_release=None)))


if __name__=="__main__":prepare(*(Path(v).resolve() for v in sys.argv[1:]))
