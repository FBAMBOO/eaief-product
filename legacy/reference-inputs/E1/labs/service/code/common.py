import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
import time

def args():
    parser = argparse.ArgumentParser()
    for option in ["f1", "out", "bins"]:
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument("--pg", type=Path, default=Path("C:/Program Files/PostgreSQL/16/bin"))
    result = parser.parse_args()
    result.f1 = result.f1.resolve()
    result.out = result.out.resolve()
    result.out.mkdir(parents=True, exist_ok=True)
    return result

def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

def jsonl(path, data):
    with path.open("w", encoding="utf-8") as stream:
        for row in data:
            stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]

def wait_ready(check, process, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process and process.poll() is not None:
            raise RuntimeError(f"child exited {process.returncode}")
        try:
            if check():
                return
        except (OSError, ConnectionError):
            pass
        time.sleep(.05)
    raise TimeoutError("isolated service did not become ready")

def pct(samples, p=0.95):
    import math
    return sorted(samples)[max(0, math.ceil(len(samples)*p)-1)]
