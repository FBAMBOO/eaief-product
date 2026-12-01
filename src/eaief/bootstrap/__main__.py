"""Launch the pinned Windows x64 stdio port for bounded internal Core development."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
RUNTIME_SHA256 = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
WORKER_SHA256 = "cd93a6714929fd402642213a289da83dcc6c6e5e4039a9b915a036f2a6fd06d6"


def launch(archive, profile):
    expected = {
        "protocol": "eaief-offline-core-v1", "mode": "offline-stdio", "abi": "cpython-314",
        "platform": "win-amd64", "runtime_sha256": RUNTIME_SHA256, "worker_sha256": WORKER_SHA256,
        "external_operations": [],
    }
    if os.name != "nt" or json.loads(profile.read_bytes()) != expected:
        raise ValueError("OFFLINE_PROFILE_MISMATCH")
    worker = (HERE / "offline_port.py").read_bytes()
    if hashlib.sha256(worker).hexdigest() != WORKER_SHA256:
        raise ValueError("WORKER_DIGEST_MISMATCH")
    image = archive.read_bytes()
    if hashlib.sha256(image).hexdigest() != RUNTIME_SHA256:
        raise ValueError("RUNTIME_DIGEST_MISMATCH")
    with tempfile.TemporaryDirectory(prefix="eaief-core-") as temporary:
        stage = Path(temporary)
        # The input is the byte-verified, immutable PSF embeddable distribution.
        with zipfile.ZipFile(io.BytesIO(image)) as distribution:
            distribution.extractall(stage)
        port = stage / "offline_port.py"
        port.write_bytes(worker)
        system_root = os.environ["SystemRoot"]
        environment = {"SystemRoot": system_root, "PATH": str(Path(system_root) / "System32"),
                       "TMP": temporary, "TEMP": temporary}
        command = [stage / "python.exe", "-I", "-S", "-B", "-u", port]
        with subprocess.Popen(command, cwd=stage, env=environment) as process:
            try:
                return process.wait()
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-archive", type=Path, required=True)
    parser.add_argument("--profile", type=Path, default=HERE / "profile.json")
    args = parser.parse_args()
    try:
        status = launch(args.runtime_archive, args.profile)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        status = 2
    raise SystemExit(status)
