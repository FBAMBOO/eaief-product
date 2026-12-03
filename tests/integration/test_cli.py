import json
import os
import shutil
import subprocess
import sys
import sysconfig
from importlib.metadata import version

import pytest
from click.testing import CliRunner

from eaief.cli import main

pytestmark = pytest.mark.integration


def test_installed_cli_version_and_redacted_config(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("EAIEF_")}
    env["EAIEF_SECRETS"] = '{"api":"secret://env/SAMPLE_TOKEN"}'
    env["SAMPLE_TOKEN"] = "example-credential"
    executable = shutil.which("eaief", path=sysconfig.get_path("scripts"))
    assert executable is not None

    def run(*arguments):
        return subprocess.run(
            [executable, *arguments],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )

    assert run("--version").stdout.strip() == f"eaief, version {version('eaief')}"
    valid = run("config", "show")
    assert valid.returncode == 0
    assert json.loads(valid.stdout)["secrets"] == {"api": "**********"}
    assert "SAMPLE_TOKEN" not in valid.stdout + valid.stderr
    assert "example-credential" not in valid.stdout + valid.stderr
    env["EAIEF_SECRETS"] = '{"api":"example-credential"}'
    invalid = run("config", "show")
    assert invalid.returncode != 0 and invalid.stdout == ""
    assert json.loads(invalid.stderr)["type"] == "urn:eaief:problem:invalid-configuration"
    assert "example-credential" not in invalid.stderr


def test_cli_configuration_exit_codes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    supplied = {
        "EAIEF_SECRETS": '{"key":"secret://file/sample"}',
        "EAIEF_LOG_LEVEL": "INFO",
        "EAIEF_CONTROL_MODE": "hybrid",
    }
    good = runner.invoke(main, ["config", "show"], env=supplied)
    assert good.exit_code == 0
    assert json.loads(good.output)["secrets"]["key"] == "**********"
    bad = runner.invoke(main, ["config", "show"], env={**supplied, "EAIEF_LOG_LEVEL": "invalid"})
    assert bad.exit_code == 1
    assert json.loads(bad.output)["type"] == "urn:eaief:problem:invalid-configuration"


@pytest.mark.parametrize("launcher", ["eaief.EXE", "eaief"])
def test_version_banner_is_independent_of_launcher(tmp_path, launcher):
    # Each launcher gets a fresh process, as it would from a user's shell.
    entry = (
        "import sys\nfrom eaief.cli import main\nmain(args=['--version'], prog_name=sys.argv[1])"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", entry, launcher],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    assert result.stdout.strip() == f"eaief, version {version('eaief')}"
