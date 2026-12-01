"""F0 replay of the signed historical fixtures in fresh local directories."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def replay(task, inputs, output):
    temp = Path(tempfile.gettempdir())
    f1, e1, e2, e3 = (inputs / key for key in ("F11", "E1", "E2", "E3"))
    service = temp / "eaief_e2_service/venv/Scripts/python.exe"
    integration = temp / "ei2integration-r2/Scripts/python.exe"
    output.mkdir(parents=True, exist_ok=False)
    log = []

    def run(label, python, script, *args):
        command = list(map(str, [python, "-B", "-X", "utf8", script, *args]))
        start = time.perf_counter()
        proc = subprocess.run(command, capture_output=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                              DO_NOT_TRACK="1", HF_HUB_OFFLINE="1", OTEL_SDK_DISABLED="true"), timeout=600)
        (output / (label + ".stdout")).write_bytes(proc.stdout)
        (output / (label + ".stderr")).write_bytes(proc.stderr)
        log.append(dict(label=label, command=command, elapsed_s=time.perf_counter()-start,
                        script_sha256=hashlib.sha256(script.read_bytes()).hexdigest(), returncode=proc.returncode))
        (output / "commands.json").write_text(json.dumps(log, indent=2), encoding="utf8")
        return proc.returncode

    if task == "X-A11":
        run("adapters", integration, e1 / "labs/integration/p11.py", "--f1", f1, "--out", output / "adapters")
        run("host", service, e2 / "service/code/host_trial.py", "--f1", f1, "--e1", e1,
            "--work", output, "--out", output / "host")
    elif task == "X-A13":
        run("interleave", sys.executable, e2 / "recovery/fence.py", output / "interleave")
        run("domains", service, e2 / "recovery/domains.py", "--out", output / "domains")
        run("wrong_grant", service, e2 / "recovery/holdout.py", output / "wrong_grant.json")
        with tempfile.TemporaryDirectory(prefix="eaief-custody-") as td:
            copy = Path(td) / "E3"
            shutil.copytree(e3, copy, ignore=shutil.ignore_patterns("baseline", "__pycache__"))
            gate = copy / "review/gate"
            for name in ("retention-before.json", "retention-after.json", "independent-results.json"):
                (gate / name).unlink()
            run("retention", sys.executable, gate / "check-gate.py", "--archive", e3 / "baseline/EAIEF_F2_E2_zh.zip",
                "--xsd", temp / "eaief-e3-rdl-schema-1125", "--nuget",
                temp / "eaief_e2_reportviewer_packages/microsoft.reportingservices.reportviewercontrol.winforms.150.1652.0.nupkg")
            for name in ("retention-before.json", "retention-after.json"):
                if (gate / name).exists():
                    shutil.copyfile(gate / name, output / name)
    return max(row["returncode"] for row in log)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["X-A11", "X-A13"])
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.exit(replay(args.task, args.inputs.resolve(), args.output.resolve()))
