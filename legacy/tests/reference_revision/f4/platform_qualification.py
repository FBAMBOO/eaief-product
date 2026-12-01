"""Exercise the available named host and reporting components under their own card receipts."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops"))
from reference_dispatch import QUEUE, RUN, atomic, decode, encoded, read, ref, require

TEMP = Path(gettempdir())
INPUT = ROOT / ".runtime/verified"
CANDIDATE = RUN / "reference-product-004/EAIEF-REF.zip"
DIRS = {"W08-T03": "w08-platform-004", "W11-T03": "w11-host-004"}


def write(path, value):
    require(not path.exists(), "Immutable observation exists: " + path.name)
    atomic(path, encoded(value))


def witness(card, folder):
    permit = "S-SCOPE-" + card
    pointer = decode((QUEUE / "current.json").read_bytes())["ledger"]
    native = read(pointer)
    row, trial = native["nodes"][permit], native["nodes"][card]
    require(row["state"] == "ACCEPTED" and not trial["waiting_on"] and trial["state"] in {"READY","INCONCLUSIVE","REWORK"}, "Card not admitted")
    subject = ref(folder / (permit + ".json"))
    require(row["subject"] == subject, "Different source permission")
    grant = read(subject)["grant"]
    now = datetime.now(timezone.utc).isoformat()
    require(grant["candidate"] == ref(CANDIDATE) and grant["from"] <= now < grant["until"], "Wrong target/window")
    return dict(node_id=card, permit=permit, checked_at=now, central_ledger=pointer, receipt=row["receipt"],
                subject=subject, target_sha256=grant["candidate"]["sha256"], state=trial["state"]), grant


def host(folder):
    with TemporaryDirectory(prefix="w11sdk-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp)
        with ZipFile(CANDIDATE) as archive:
            for name, digest in json.loads(archive.read("inventory.json")).items():
                path = (home / name).resolve()
                require(path.is_relative_to(home), "Unexpected distribution path")
                data = archive.read(name)
                require(sha256(data).hexdigest() == digest, "Changed distributed component")
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(data)
        harness = Path("tests/agent/control_modes.py")
        registry = Path("evidence/admission/project-development/dispatch/current.json")
        for member in (harness, registry, registry.parent / json.loads((ROOT/registry).read_bytes())["registry"]["path"]):
            target = home/member
            target.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(ROOT/member,target)
        weights = TEMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"
        rights = json.loads((RUN/"admission/model-rights/rights.json").read_bytes())
        require(sha256(weights.read_bytes()).hexdigest() == rights["local_sha256"], "Model changed")
        args = [sys.executable,"-I","-B","-X","utf8",home/harness,INPUT,TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
                TEMP/"e3q11-llama",weights,folder/"native"]
        proc = subprocess.run(args,cwd=home,capture_output=True,timeout=240)
        (folder/"host.log").write_bytes(proc.stdout+proc.stderr)
        require(proc.returncode == 0, "Host replay failed; see host.log")
    native = folder / "native"
    checks = decode((native/"checks.json").read_bytes())
    wire = decode((native/"model-wire.json").read_bytes())
    cells = decode((native/"cells.json").read_bytes())
    require(all(v["passed"] and v["observed"] == v["expected"] for v in checks) and len(cells)==12, "Failed measured host expectation")
    return dict(runs=1,local_GGUF_calls=len(wire),tokens_per_call=max(v["observation"]["output_tokens"] for v in wire),
                actual_loopback_intakes=len({r["source_receipt"] for r in cells}),external_sends=0,external_cost=0)


def fabric_compile(folder):
    env = dict(os.environ, DBT_SEND_ANONYMOUS_USAGE_STATS="false", DO_NOT_TRACK="1", PYTHONUTF8="1")
    exe = TEMP/"e3q11c/fabric/Scripts/dbt.exe"
    result = {}
    with TemporaryDirectory(prefix="w08fabric-") as tmp:
        work = Path(tmp)
        env.update(HOME=tmp,USERPROFILE=tmp,AZURE_CONFIG_DIR=str(work/"disposable-azure"))
        (work/"dbt_project.yml").write_text("name: eaief\nversion: '1.0'\nconfig-version: 2\nprofile: isolated\n",encoding="utf8")
        (work/"profiles.yml").write_text("isolated:\n  target: offline\n  outputs:\n    offline:\n      type: fabric\n      server: '127.0.0.1,1'\n      database: synthetic\n      schema: synthetic\n      authentication: CLI\n",encoding="utf8")
        with ZipFile(folder/"native/group-01/native.zip") as native:
            for key in native.namelist():
                if key.startswith(("ci/models/","ci/tests/")):
                    output = work/key[3:]
                    output.parent.mkdir(parents=True,exist_ok=True)
                    output.write_bytes(native.read(key))
        for command in ("parse","compile"):
            args = [exe, command,"--project-dir",work,"--profiles-dir",work,"--no-partial-parse","--no-use-colors"]
            if command == "compile": args.extend(["--no-populate-cache","--no-introspect","--select","fct_employee_productivity_daily"])
            proc = subprocess.run(args,env=env,cwd=work,capture_output=True,timeout=120)
            (folder/(command+".log")).write_bytes(proc.stdout+proc.stderr)
            finding = {"returncode":proc.returncode,"adapter":"fabric","external_endpoint":None}
            if proc.returncode == 0:
                manifest = json.loads((work/"target/manifest.json").read_bytes())
                node = manifest["nodes"]["model.eaief.fct_employee_productivity_daily"]
                require(manifest["metadata"]["adapter_type"]=="fabric" and len(node["depends_on"]["nodes"])==3,"Incorrect sources/adapter")
                finding["sources"] = node["depends_on"]["nodes"]
                if command == "compile":
                    sql = node["compiled_code"]
                    require("employee_dim" in sql and "{{" not in sql, "Missing compiled model")
                    (folder/"fabric-compiled.sql").write_text(sql,encoding="utf8")
            result[command] = finding
    write(folder/"offline-fabric.json",result)


def report(folder,validator):
    env = dict(os.environ, EAIEF_REPORT_REFERENCE_BUILD=str(CANDIDATE))
    proc = subprocess.run([sys.executable,"-I","-B","-X","utf8",ROOT/"tests/reference_revision/report_lifecycle.py",
                           folder/"native",validator],env=env,cwd=ROOT,capture_output=True,timeout=1200)
    (folder/"report.log").write_bytes(proc.stdout+proc.stderr)
    require(proc.returncode == 0, "Report replay failed; see report.log")
    fabric_compile(folder)
    summary = decode((folder/"native/summary.json").read_bytes())
    return dict(groups=len(list((folder/"native").glob("group-*"))),source_watermarks=summary["distinct_source_marks"],
                receiver_items=summary["received_deliveries"],rollbacks=summary["round_rollbacks"],external_cost=0,external_delivery=0,
                offline_parses=1,offline_compiles=1)


if __name__ == "__main__":
    card = sys.argv[1]
    folder = RUN/"admission"/DIRS[card]
    start, grant = witness(card,folder)
    write(folder/"start.json",start)
    used = host(folder) if card=="W11-T03" else report(folder,Path(sys.argv[2]).resolve(strict=True))
    finish, ending = witness(card,folder)
    require(grant == ending and all(0 <= n <= grant["limits"][k] for k,n in used.items()), "Changed or exceeded grant")
    write(folder/"finish.json",finish)
    observations = {k:grant[k] for k in ("environment","tenant","account","operation","oracle")}
    write(folder/"execution-permit.json",dict(**observations,start=start,finish=finish,consumption=used))
