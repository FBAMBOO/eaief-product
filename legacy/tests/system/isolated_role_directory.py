"""Read each synthetic principal's own views from the archived SIM candidate over loopback."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
from tempfile import gettempdir
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
CANDIDATE = ROOT / "evidence/isolated-development/20261130/product-candidate/EAIEF-SIM.zip"
VIEW_USERS = {
    "U01": "task-requester task-analyst resource-requester",
    "U02": "source-steward",
    "U03": "info-types info-steward info-verifier",
    "U04": "context-requester context-auditor",
    "U05": "plan-analyst plan-engineer plan-reviewer resource-requester",
    "U06": "approver-a",
    "U07": "operator",
    "U08": "author verifier business_approver publisher security reader custodian",
    "U09": "ops-evaluator ops-auditor ops-admin ops-check ops-release ops-backup ops-restore",
}


def observe(home, validator):
    pin = json.loads((CANDIDATE.parent / "readback.json").read_bytes())["candidate_sha256"]
    assert sha256(CANDIDATE.read_bytes()).hexdigest() == pin
    allowed = {}
    for view, people in VIEW_USERS.items():
        for actor in people.split():
            allowed.setdefault(actor, set()).add(view)
    product = home / "candidate"
    product.mkdir()
    with ZipFile(CANDIDATE) as package:
        inventory = json.loads(package.read("inventory.json"))
        for relative, expected in inventory.items():
            path = (product / relative).resolve()
            raw = package.read(relative)
            assert path.is_relative_to(product) and sha256(raw).hexdigest() == expected
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
    workspace = runpy.run_path(str(product / "integrations/20261130/context-inspector/workspace.py"))
    paths = workspace["defaults"]()
    paths.update(inputs=ROOT / ".runtime/verified", validator_python=validator)
    runtime = home / "service"
    runtime.mkdir()
    observations = []
    with workspace["running"](runtime, paths) as (session, _, _, _):
        from eaief.ui.__main__ import http
        assert set(allowed) == set(session["actors"]), "Unexpected synthetic principal roster"
        for actor, expected in sorted(allowed.items()):
            token = session["actors"][actor]
            code, body, _ = http(session["port"], token, "/api/views")
            assert code == 200, (actor, code)
            directory = json.loads(body)
            ids = [entry["id"] for entry in directory["views"]]
            assert directory["principal"]["actor"] == actor and sorted(ids) == sorted(expected), (actor, ids, expected)
            views = []
            for key in sorted(ids):
                result, contents, _ = http(session["port"], token, "/api/views/" + key)
                assert result == 200, (actor, key, result)
                listing = json.loads(contents)
                assert listing["descriptor"]["id"] == key and isinstance(listing["items"], list)
                views.append(dict(view=key, status=result, state=listing["state"],
                                  rows=len(listing["items"]), body_sha256=sha256(contents).hexdigest()))
            observations.append(dict(actor=actor, role=directory["principal"]["role"],
                                     expected_views=sorted(expected), observed_views=views))
    report = dict(observed_at=datetime.now(timezone.utc).isoformat(), environment="synthetic loopback",
                  candidate_sha256=pin, inventory_files=len(inventory),
                  script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(), principals=observations,
                  cases=["T-AC02-N", "T-AC11-P", "T-AC11-N"],
                  coverage="Normal first-party role directory and read-only access to each granted view.",
                  remaining="Scoped independent security evaluation and evidence for the frozen cases.")
    return report


def run(output, validator):
    temp = Path(gettempdir()).resolve()
    home = temp / ("eaief-scope-" + uuid4().hex)
    home.mkdir(mode=0o755)
    try:
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", __file__,
                        "--observe", str(home), str(validator)], check=True, timeout=240)
        raw = (home / "readback.json").read_bytes()
    finally:
        # Windows releases the candidate's imported ZIP handle when the service process exits.
        assert home.resolve().parent == temp and home.name.startswith("eaief-scope-")
        def retry_readonly(remove, name, error):
            path = Path(name)
            if not (path.resolve().is_relative_to(home) and isinstance(error, PermissionError)
                    and path.is_file() and path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY):
                raise error
            os.chmod(path, stat.S_IWRITE)
            remove(path)
        shutil.rmtree(home, onexc=retry_readonly)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as file:
        file.write(raw)
    observations = json.loads(raw)["principals"]
    print(len(observations), "principals,", sum(len(o["observed_views"]) for o in observations), "role-view reads")


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        directory = Path(sys.argv[2])
        report = observe(directory, Path(sys.argv[3]))
        (directory / "readback.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    else:
        run(Path(sys.argv[1]), Path(sys.argv[2]).resolve())
