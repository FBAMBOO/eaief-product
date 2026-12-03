"""Install a validated wheel into an empty environment and run its CLI outside the checkout."""

import json
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

from check_wheel import check_wheel

if __name__ == "__main__":
    directory = Path(sys.argv[1]).resolve()
    (wheel,) = directory.glob("*.whl")
    count = check_wheel(wheel)
    print(f"{wheel.name}: {count} package and metadata entries", flush=True)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        environment = venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt")
        environment.create(root / "venv")
        paths = environment.ensure_directories(root / "venv")
        arguments = [paths.env_exec_cmd, "-m", "pip", "install", str(wheel)]
        subprocess.run(arguments, cwd=root, check=True)
        executable = Path(paths.bin_path) / ("eaief.exe" if os.name == "nt" else "eaief")
        environment_vars = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith("EAIEF_") and k != "PYTHONPATH"
        }
        installed_version = subprocess.check_output(
            [
                paths.env_exec_cmd,
                "-I",
                "-c",
                "from importlib.metadata import version; print(version('eaief'))",
            ],
            cwd=root,
            env=environment_vars,
            encoding="utf-8",
        ).strip()
        banner = subprocess.check_output(
            [executable, "--version"], cwd=root, env=environment_vars, encoding="utf-8"
        ).strip()
        if banner != f"eaief, version {installed_version}":
            raise SystemExit(f"Unexpected installed CLI version output: {banner!r}")
        print(banner, flush=True)
        output = subprocess.check_output(
            [executable, "config", "show"], cwd=root, env=environment_vars, encoding="utf-8"
        )
        assert json.loads(output)["secrets"] == {}

        subprocess.run(
            [executable, "contracts", "export"], cwd=root, env=environment_vars, check=True
        )
        for operation in ("upgrade", "check"):
            subprocess.run(
                [executable, "migrate", operation, "--database", str(root / "smoke.sqlite")],
                cwd=root,
                env=environment_vars,
                check=True,
            )
        bundle = json.loads((root / "contracts/v3/eaief.v3.schema.json").read_bytes())
        assert "Payload_observation" in bundle["$defs"] and "Task" in bundle["$defs"]
        subprocess.run(
            [
                paths.env_exec_cmd,
                "-I",
                "-c",
                "from importlib.util import find_spec; from eaief.ports.testing import store_kit; "
                "assert find_spec('hypothesis') is None and find_spec('pytest') is None; "
                "assert find_spec('asyncpg') is None; "
                "from eaief.model.payloads import registered_builtins, SOURCE_DOCUMENT; "
                "from eaief.services.registry import TypeRegistry; "
                "definitions = dict(registered_builtins()); "
                "assert len(definitions) == 34 and "
                "{SOURCE_DOCUMENT, 'eaief.entity', 'eaief.definition', 'eaief.equivalence', 'eaief.relation'} <= definitions.keys()",
            ],
            cwd=root,
            env=environment_vars,
            check=True,
        )
