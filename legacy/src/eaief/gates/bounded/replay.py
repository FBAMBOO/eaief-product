"""Replay only the internally authorized G1-r1 sealed rule set. Python 3.12+ launcher."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

BASELINE = "531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604"
RUNTIME = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
SUBJECT = "21f8df8959508bc67a1ab298d6dd2aae62983b9611267e0def0a9042fe73af23"

def require_bytes(data, expected, name):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Digest mismatch: {name}")
    return data

def launch(archive, runtime, output):
    raw = require_bytes(archive.read_bytes(), BASELINE, "E3")
    interpreter = require_bytes(runtime.read_bytes(), RUNTIME, "interpreter")
    with tempfile.TemporaryDirectory(prefix="eaief-bounded-") as work:
        stage = Path(work)
        with ZipFile(io.BytesIO(raw)) as e3:
            def read3(key):
                return e3.read("EAIEF_F2_E3_zh/" + key)
            subject = json.loads(require_bytes(read3("governance/G1/G1-subject.json"), SUBJECT, "G1"))
            effective = json.loads(read3("governance/effective.json"))
            if effective["G1_subject"] != SUBJECT or "A06-G" not in effective["effective_scope"]:
                raise ValueError("A06-G outside effective scope")
            for key, digest in effective["review_evidence"].items():
                require_bytes(read3(key), digest, key)
            approval = effective["approval_evidence"]
            require_bytes(read3(approval["path"]), approval["sha256"], "approval")
            with ZipFile(io.BytesIO(read3("baseline/EAIEF_F2_E2_zh.zip"))) as e2:
                def read2(key):
                    return e2.read("EAIEF_F2_E2_zh/" + key)
                with ZipFile(io.BytesIO(read2("baseline/EAIEF_F2_E1_zh.zip"))) as e1:
                    for key, digest in subject["bindings"].items():
                        data = e1.read("EAIEF_F2_zh/" + key[3:]) if key.startswith("E1/") else read2(key)
                        data = require_bytes(data, digest, key)
                        if key.startswith(("reasoning/", "review/reasoning/")):
                            (stage / Path(key).name).write_bytes(data)
        with ZipFile(io.BytesIO(interpreter)) as bundle:
            bundle.extractall(stage / "runtime")
        output.mkdir(parents=True, exist_ok=False)
        child = Path(__file__).with_name("_sealed.py").resolve()
        # Embeddable ._pth isolates imports. No project or user packages participate.
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        process = subprocess.run([str(stage / "runtime/python.exe"), "-I", "-B", "-X", "utf8",
                                  str(child), str(stage), str(output.resolve()), str(archive.resolve()), str(runtime.resolve())],
                                 cwd=stage, env=env, capture_output=True)
        (output / "process.log").write_bytes(process.stdout + process.stderr)
        (output / "run.json").write_text(json.dumps({
            "task":"W05-T01", "scope":"A06-G", "subject":SUBJECT, "archive":BASELINE,
            "runtime":RUNTIME, "bindings":subject["bindings"], "returncode":process.returncode,
            "source":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "child":hashlib.sha256(child.read_bytes()).hexdigest(),
            "command":"python -I -B -X utf8 replay.py <E3-archive> <signed-runtime-zip> <fresh-output>",
            "review":"pending independent replay"
        }, indent=2), encoding="utf8")
        process.check_returncode()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("archive", "runtime", "output"):
        parser.add_argument(argument, type=Path)
    launch(**vars(parser.parse_args()))
