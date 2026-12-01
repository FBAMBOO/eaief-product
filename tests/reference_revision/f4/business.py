"""Run the compiled reporting model and transfer an approved synthetic order across a process restart."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "integrations/20261130/work-orders")]
from transfer import provision
from adapters.work_orders import WorkOrders, pin


def run(arm, seed, out):
    out.mkdir(parents=True)
    checked = []
    def check(case, test, actual, expected):
        checked.append(dict(case=case, test=test, actual=actual, expected=expected, passed=actual==expected))
        assert actual == expected, test

    report = ROOT / "evidence/isolated-development/20261130/owner-local-cases-003"
    gold = json.loads((report / "gold.json").read_bytes())
    reader = ROOT / "tests/system/acceptance/owner-local/read_daily.py"
    raw = {"ci_zip_sha256": sha256((report / "ci.zip").read_bytes()).hexdigest(),
           "gold_sha256": sha256((report / "gold.json").read_bytes()).hexdigest(),
           "reader_sha256": sha256(reader.read_bytes()).hexdigest()}
    with TemporaryDirectory() as temp:
        work = Path(temp)
        with ZipFile(report / "ci.zip") as z:
            for rev in ("v1", "v2"):
                folder = work / rev
                folder.mkdir()
                for filename in ("manifest.json", "source.json"):
                    (folder / filename).write_bytes(z.read(f"observations/{rev}/{filename}"))
                data = subprocess.check_output([Path(gettempdir()) / "e3q11c/dbt/python.exe", "-I", "-B", reader, folder], timeout=70)
                check("T-AC10-P", "Compiled SQL keyed by business day and effective manager, "+rev, json.loads(data), gold[rev])
        dbpath = work / "source.sqlite"
        order = f"SIM-{arm}-{seed}"
        source, users, request = provision(dbpath, order, "Source", "Planning")
        expected_digest = pin(dict(operation="transfer_work_order", environment="SIM", request=request))
        check("T-AC12-P", "Independent observer before proposal", source.readback(users["observer"], request),
              {"state":"unverified", "receipt":None})
        check("T-AC12-P", "Source accepts exact proposed business tuple", source.prepare(users["requester"], request),
              expected_digest)
        source.approve(users["approver"], request, time()+180)
        before = source.readback(users["observer"], request)
        check("T-AC12-P", "Approval alone has no source effect", before["state"], "unverified")
        child = subprocess.run([sys.executable, "-I", "-B", __file__, "--commit"], input=json.dumps(
            [str(dbpath), users["executor"], request]).encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=True, timeout=45)
        check("T-AC13-P", "Successful worker exited with no returned effect receipt", [child.returncode,child.stdout.decode()], [0,""])
        reopened = WorkOrders(dbpath)
        result = reopened.readback(users["observer"],request)
        check("T-AC12-P", "Independent reader opens committed source after worker exit", result,
              dict(state="verified",receipt=expected_digest,order=order,before_team="Source",after_team="Planning",after_revision=8))
        check("T-AC13-R", "New worker recovers original durable receipt on ordinary retry",
              reopened.submit(users["executor"],request), dict(state="accepted",receipt=expected_digest))
        with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
            effects = db.execute("SELECT body_pin,old_team,new_team,before_revision,after_revision,approver,executor FROM effects").fetchall()
            check("T-AC13-R","Exactly one native mutation across separate process and retry", [list(row) for row in effects],
                  [[expected_digest,"Source","Planning",7,8,"sim-approver","sim-executor"]])
        raw["transfer"] = dict(request=request, result=result, child_status=child.returncode, authorized_roles=list(users))
    for name,value in (("native",raw),("checks",checked)):
        (out / (name+".json")).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf8")


if __name__ == "__main__":
    if sys.argv[1:] == ["--commit"]:
        path, token, request = json.load(sys.stdin)
        WorkOrders(path).submit(token, request)
    else:
        run(sys.argv[1],int(sys.argv[2]),Path(sys.argv[3]))
