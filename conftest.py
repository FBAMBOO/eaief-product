"""Run the #33 observer after the existing Windows serial, coverage-free proof session."""

import os
import sys
from pathlib import Path
from runpy import run_path


def pytest_sessionfinish(session, exitstatus):
    if (
        exitstatus == 0
        and sys.platform == "win32"
        and os.environ.get("GITHUB_JOB") == "sqlite-proof"
        and os.environ.get("ISSUE33_CHILD") != "1"
        and session.config.getoption("markexpr") == "proof and not postgres"
        and session.config.getoption("no_cov")
        and not hasattr(session.config, "workerinput")
    ):
        observer = Path(__file__).resolve().parent / "diagnostics" / "issue33" / "windows.py"
        measure = run_path(str(observer))["measure"]
        reporter = session.config.pluginmanager.getplugin("terminalreporter")
        if not measure(reporter.write_line):
            session.exitstatus = 1
