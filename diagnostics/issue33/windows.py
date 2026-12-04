"""Measure the first installation serially on the runner after its proof tests finish."""

import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

TARGET = "tests/integration/test_type_registry.py::test_all_shipped_model_types_are_addressable_and_registered_once"


def sample_processes():
    script = (
        "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine "
        "| ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-command", script],
        capture_output=True,
        check=True,
        timeout=20,
    )
    processes = {p["ProcessId"]: p for p in json.loads(result.stdout.decode(errors="replace"))}
    own = os.getpid()
    ancestors = set()
    p = own
    while p in processes and p not in ancestors:
        ancestors.add(p)
        p = processes[p]["ParentProcessId"]
    competing = []
    for pid, info in processes.items():
        name = (info["Name"] or "").lower()
        if not name.startswith(("python", "pytest", "uv.", "tox.", "nox.", "ctest.", "vstest.")):
            continue
        if not re.search(
            r"\b(pytest|py\.test|tox|nox|ctest|vstest|unittest)\b", info["CommandLine"] or "", re.I
        ):
            continue
        visited = set()
        p = pid
        while p in processes and p not in visited and p != own:
            visited.add(p)
            p = processes[p]["ParentProcessId"]
        if pid not in ancestors and p != own:
            competing.append({"pid": pid, "image": name})
    return {"utc": datetime.now(UTC).isoformat(), "other": competing}


def measure(report):
    checks = []
    stop = threading.Event()

    def observe():
        try:
            checks.append(sample_processes())
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            checks.append({"observation_error": type(e).__name__})

    def monitor():
        while not stop.wait(2):
            observe()

    with tempfile.TemporaryDirectory(prefix="eaief-issue33-") as root_name:
        root = Path(root_name)
        repo = Path(__file__).resolve().parents[2]
        observe()
        worker = threading.Thread(target=monitor)
        worker.start()
        try:
            env = os.environ.copy()
            env.update(
                ISSUE33_CHILD="1",
                ISSUE33_OUTPUT=str(root),
                PYTEST_ADDOPTS="",
                PYTHONPATH=os.pathsep.join((str(Path(__file__).parent), str(repo))),
            )
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--no-cov",
                "-n",
                "0",
                "-m",
                "",
                "-p",
                "phase",
                "--basetemp=" + str(root / "pytest"),
                "-k",
                "sqlite",
                TARGET,
            ]
            result = subprocess.run(command, cwd=repo, env=env, capture_output=True, text=True)
        finally:
            stop.set()
            worker.join()
        observe()
        report(result.stdout)
        if result.stderr:
            report(result.stderr)
        rows = [
            json.loads(f.read_text(encoding="utf-8")) for f in sorted(root.glob("sample*.json"))
        ]
        for row in rows:
            report("ISSUE33_WINDOWS " + json.dumps(row, sort_keys=True))
        report(
            "ISSUE33_OCCUPANCY "
            + json.dumps(
                {
                    "checks": checks,
                    "python": platform.python_version(),
                    "sqlite": sqlite3.sqlite_version,
                    "coverage": False,
                    "child_exit": result.returncode,
                    "cpu": os.cpu_count(),
                }
            )
        )
        return (
            result.returncode == 0
            and len(rows) == len({r["fixture"] for r in rows}) == 20
            and all(r["error"] is None for r in rows)
            and all(c.get("other") == [] for c in checks)
        )
