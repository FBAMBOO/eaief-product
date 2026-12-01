"""Start the fixed R3 loopback profile. The default offline Core profile stays independently runnable."""
import argparse
from contextlib import contextmanager
import gzip
from hashlib import sha256
from http import HTTPStatus
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from uuid import uuid4
from wsgiref.simple_server import make_server, WSGIRequestHandler
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
IMAGE = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
WORKER = "ad23f456b968a615a152d6f7f27bfb04ef1c75eba9c7d10344018f66ca59b3cd"
RUNTIME_MEMBERS = "c017228368f301d871e9fa2db216518ec0c33f7129fb17d5e20d0654358ffc8c"


def checked(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"R3 lock mismatch: {path.name}")
    return raw


@contextmanager
def open_authority(runtime_archive, service_runtime, contracts, grants, database):
    if os.name != "nt":
        raise ValueError("Windows x64 required")
    grants, database = Path(grants).resolve(strict=True), Path(database).resolve()
    worker = checked(HERE / "r3_worker.py", WORKER)
    guard = checked(HERE.parent / "bootstrap/offline_port.py", "cd93a6714929fd402642213a289da83dcc6c6e5e4039a9b915a036f2a6fd06d6")
    schema = checked(Path(contracts) / "eaief.v2.schema.json", "7bbe5871d58556bbe292e715f7d66e6af60a1fab39b60f666261ea40bd38d6b7")
    inventory = gzip.decompress((ROOT / "evidence/core/inventory-01/service314.jsonl.gz").read_bytes())
    if sha256(inventory).hexdigest() != RUNTIME_MEMBERS:
        raise ValueError("R3 dependency manifest mismatch")
    with tempfile.TemporaryDirectory(prefix="eaief-r3-") as temporary:
        stage = Path(temporary)
        with zipfile.ZipFile(io.BytesIO(checked(Path(runtime_archive), IMAGE))) as image:
            image.extractall(stage)
        packages = stage / "packages"
        for line in inventory.splitlines():
            rel, digest, _ = json.loads(line)
            if rel.startswith("Lib/site-packages/"):
                destination = packages / rel.removeprefix("Lib/site-packages/")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(checked(Path(service_runtime) / rel, digest))
        (stage / "schema.json").write_bytes(schema)
        (stage / "r3_worker.py").write_bytes(worker)
        (stage / "offline_port.py").write_bytes(guard)
        system = os.environ["SystemRoot"]
        environment = {"SystemRoot":system, "PATH":str(Path(system) / "System32"), "TEMP":temporary, "TMP":temporary}
        argv = [stage / "python.exe", "-I", "-S", "-B", "-u", stage / "r3_worker.py", packages, grants, database]
        with subprocess.Popen(argv, cwd=stage, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                ready = json.loads(process.stdout.readline())
                if ready != {"ready":"r3-local-stdio-v1", "abi":"cpython-314"}:
                    raise ValueError("R3 Core handshake failed")
                lock = threading.Lock()

                def exchange(request):
                    with lock:
                        process.stdin.write(json.dumps(request, ensure_ascii=True).encode("ascii") + b"\n")
                        process.stdin.flush()
                        return json.loads(process.stdout.readline())

                yield process, exchange
            finally:
                if process.poll() is None:
                    process.stdin.close()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


def gateway(exchange):
    def wsgi(env, start):
        try:
            size = int(env.get("CONTENT_LENGTH") or 0)
            if not 0 <= size <= 1024*1024:
                raise ValueError("frame size")
            token = env.get("HTTP_AUTHORIZATION", "")
            request = dict(method=env["REQUEST_METHOD"], path=env["PATH_INFO"],
                           token=token[7:] if token.startswith("Bearer ") else "", wire=env.get("HTTP_EAIEF_CONTRACT"),
                           key=env.get("HTTP_IDEMPOTENCY_KEY"), body=env["wsgi.input"].read(size).decode("utf-8"))
        except (ValueError, UnicodeError):
            status, code = 400, "INVALID_FRAME"
        else:
            try:
                status, result = exchange(request)
                code = None
            except (ValueError, OSError):
                status, code = 503, "LOCAL_AUTHORITY_UNAVAILABLE"
        if code:
            result = {"type":"about:blank", "title":HTTPStatus(status).phrase, "status":status, "detail":"Local request failed",
                      "instance":"/sim/problem", "code":code, "trace_id":uuid4().hex, "retryable":False}
        headers = [("Content-Type", "application/json" if status < 400 else "application/problem+json")]
        if status == 202:
            headers.append(("Location", result["status_url"]))
        start(f"{status} {HTTPStatus(status).phrase}", headers)
        return [json.dumps(result).encode("utf-8")]
    return wsgi


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("runtime-archive", "service-runtime", "contracts", "grants", "database"):
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    with open_authority(args.runtime_archive, args.service_runtime, args.contracts, args.grants, args.database) as (_, exchange):
        with make_server("127.0.0.1", args.port, gateway(exchange), handler_class=WSGIRequestHandler) as server:
            print(json.dumps({"mode":"r3-local-stdio-v1", "host":"127.0.0.1", "port":server.server_port}), flush=True)
            server.serve_forever()
