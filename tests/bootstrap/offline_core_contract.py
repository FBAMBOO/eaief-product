"""Exercise the stdio contract and observe the real Windows child from its parent."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
import zipfile

import psutil


ROOT = Path(__file__).resolve().parents[2]
PORT = ROOT / "src/eaief/bootstrap"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check(archive, out):
    observations = []

    def observe(case, expected, actual):
        observations.append(dict(case=case, expected=expected, actual=actual, passed=expected == actual))

    with tempfile.TemporaryDirectory(prefix="eaief-probe-") as tmp:
        scratch = Path(tmp)
        marker = scratch / "business-fixture.txt"
        marker.write_bytes(b"unchanged")
        profile = json.loads((PORT / "profile.json").read_bytes())
        launch = runpy.run_path(str(PORT / "__main__.py"))["launch"]
        changed = scratch / "changed.json"
        bad_archive = scratch / "wrong.zip"
        bad_archive.write_bytes(b"not the pinned image")
        altered = scratch / "altered"
        shutil.copytree(PORT, altered)
        with (altered / "offline_port.py").open("ab") as f:
            f.write(b"# changed\n")
        changed_launch = runpy.run_path(str(altered / "__main__.py"))["launch"]
        for name, fn, image, supplied, error in [
            ("wrong_abi", launch, archive, dict(profile, abi="cpython-313"), "OFFLINE_PROFILE_MISMATCH"),
            ("wrong_profile", launch, archive, dict(profile, external_operations=["write"]), "OFFLINE_PROFILE_MISMATCH"),
            ("wrong_module_lock", launch, archive, dict(profile, worker_sha256="0"*64), "OFFLINE_PROFILE_MISMATCH"),
            ("changed_module_bytes", changed_launch, archive, profile, "WORKER_DIGEST_MISMATCH"),
            ("changed_runtime_bytes", launch, bad_archive, profile, "RUNTIME_DIGEST_MISMATCH"),
        ]:
            changed.write_text(json.dumps(supplied), encoding="utf-8")
            with patch.object(subprocess, "Popen") as spawn:
                try:
                    fn(image, changed)
                    actual_error = None
                except ValueError as exc:
                    actual_error = str(exc)
                observe(name, [error, 0], [actual_error, spawn.call_count])

        preserved = []
        with zipfile.ZipFile(archive) as z:
            expected_images = {name: sha(z.read(name)) for name in ("python.exe", "python314.dll")}
        for reason in ("shutdown", "input_closed"):
            argv = [sys.executable, "-B", str(PORT), "--runtime-archive", str(archive)]
            with subprocess.Popen(argv, cwd=scratch, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding="utf-8") as supervisor:
                child = None
                try:
                    started = json.loads(supervisor.stdout.readline())
                    child = psutil.Process(started["pid"])
                    staged = Path(child.exe()).parent
                    observe(reason + "_parent", supervisor.pid, child.ppid())
                    observe(reason + "_start", ["started", profile["protocol"], "cpython-314", "3.14.10", 64],
                            [started[k] for k in ("event", "protocol", "abi", "version", "pointer_bits")])
                    images = {Path(m.path).name.lower(): m.path for m in child.memory_maps()}
                    observe(reason + "_actual_native_images", expected_images, {
                        "python.exe": sha(Path(child.exe()).read_bytes()),
                        "python314.dll": sha(Path(images["python314.dll"]).read_bytes()),
                    })
                    observe(reason + "_native_sockets_on_start", [], child.net_connections(kind="inet"))
                    supervisor.stdin.write("health\nbusiness.write\nhealth\n")
                    supervisor.stdin.flush()
                    events = [json.loads(supervisor.stdout.readline()) for _ in range(3)]
                    observe(reason + "_protocol", ["healthy", "rejected", "healthy"], [e["event"] for e in events])
                    observe(reason + "_rejection", "UNKNOWN_OPERATION", events[1]["reason"])
                    observe(reason + "_health_identity", [started["pid"]]*2, [events[0]["pid"], events[2]["pid"]])
                    observe(reason + "_native_sockets_after_request", [], child.net_connections(kind="inet"))
                    observe(reason + "_child_processes", [], [p.pid for p in child.children()])
                    if reason == "shutdown":
                        supervisor.stdin.write("shutdown\n")
                    supervisor.stdin.close()
                    stopped = json.loads(supervisor.stdout.readline())
                    observe(reason + "_exit", ["stopped", reason, 0], [stopped["event"], stopped["reason"], supervisor.wait(10)])
                    observe(reason + "_cleanup", [False, False], [child.is_running(), staged.exists()])
                    preserved.append(dict(start=started, messages=events, stop=stopped))
                finally:
                    if child and child.is_running():
                        child.kill()
                    if supervisor.poll() is None:
                        supervisor.kill()
        observe("business_effects_on_fixture", b"unchanged".hex(), marker.read_bytes().hex())

    out.mkdir(parents=True, exist_ok=False)
    (out / "messages.json").write_text(json.dumps(preserved, indent=2), encoding="utf-8")
    (out / "checks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in observations), encoding="utf-8")
    evidence = [*PORT.glob("*.py"), PORT / "profile.json", Path(__file__).resolve(),
                out / "messages.json", out / "checks.jsonl", ROOT / "evidence/X-A01/001/subject.json"]
    manifest = dict(card="W01-T04", scope="Internal Windows x64 offline stdio port; health and shutdown only",
                    producer="Codex /root/baselines", review="SEPARATE_REVIEW_REQUIRED", formal_acceptance=False,
                    archive_sha256=sha(archive.read_bytes()), actual_loaded_images=expected_images,
                    observer=dict(python=sys.version, psutil=psutil.__version__),
                    checks=len(observations), failures=[r["case"] for r in observations if not r["passed"]],
                    artifacts={p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else p.name:
                               sha(p.read_bytes()) for p in evidence},
                    reproduction="python -B tests/bootstrap/offline_core_contract.py --runtime-archive <PSF zip> --output <fresh directory>",
                    limits="Sampled kernel TCP/UDP table and sentinel file. The controlled port shares the host logon. "
                           "No site, business write, broader OS sandbox or service-level claim.")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"{manifest['checks']} checks; {len(manifest['failures'])} failures")
    return bool(manifest["failures"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    raise SystemExit(check(args.runtime_archive.resolve(), args.output.resolve()))
