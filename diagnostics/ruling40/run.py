"""Run one fresh pytest process with its ordinary selection or the separate containment control."""

import json
import os
import subprocess
import sys
from pathlib import Path

mode, folder_name = sys.argv[1:]
folder = Path(folder_name)
observer = Path(__file__).resolve().parent
raw = folder / ("raw" if mode == "default" else "control")
raw.mkdir(parents=True, exist_ok=True)
env = os.environ.copy()
env["R40_OUT"] = str(raw)
env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(observer), env.get("PYTHONPATH"))))
command = [sys.executable, "-m", "pytest", "-p", "r40probe", "--junitxml", str(raw / f"{mode}.xml")]
if mode == "containment":
    command += [
        "-c",
        "pyproject.toml",
        "-p",
        "tests.storage.fixtures",
        "-p",
        "tests.policy.examples",
        "-p",
        "tests.stall_diagnostics",
        "--no-cov",
        str(observer / "containment.py")
        + "::test_expired_activation_releases_writer_and_later_activation_commits_once[asyncio-sqlite]",
    ]
elif mode != "default":
    raise ValueError(mode)
with (
    (raw / f"{mode}.log").open("wb") as out,
    subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc,
):
    for line in proc.stdout:
        out.write(line)
        out.flush()
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
    exit_code = proc.wait()
(raw / f"{mode}-exit.json").write_text(
    json.dumps({"pytest_exit_code": exit_code}), encoding="utf-8"
)
sys.exit(exit_code)
