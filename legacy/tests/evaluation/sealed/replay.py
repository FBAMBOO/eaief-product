"""Replay W12-T01 from its two immutable inputs in the G1 Windows runtime."""
import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


E3 = "531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604"
G1 = "21f8df8959508bc67a1ab298d6dd2aae62983b9611267e0def0a9042fe73af23"
RUNTIME = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
COVERAGE = "844fa466d924fe149505214a32f4e33c95376a59a12923b0c9271a9fac7a6459"


def verify(data, expected, label):
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise ValueError(f"{label} SHA-256 mismatch: {actual}")
    return data


def member(archive, suffix):
    matches = [name for name in archive.namelist() if name.partition("/")[2] == suffix]
    if len(matches) != 1:
        raise ValueError(f"Expected one {suffix}")
    return archive.read(matches[0])


def stage(blob, root):
    with zipfile.ZipFile(io.BytesIO(verify(blob, E3, "F2-E3"))) as e3:
        subject = json.loads(verify(member(e3, "governance/G1/G1-subject.json"), G1, "G1-r1"))
        (root / "subject.json").write_bytes(member(e3, "governance/G1/G1-subject.json"))
        (root / "coverage.json").write_bytes(member(e3, "governance/G1/coverage.json"))
        inner = member(e3, "baseline/EAIEF_F2_E2_zh.zip")
    with zipfile.ZipFile(io.BytesIO(inner)) as e2:
        e1_name = next(n for n in e2.namelist() if n.endswith("/EAIEF_F2_E1_zh.zip"))
        with zipfile.ZipFile(io.BytesIO(e2.read(e1_name))) as e1:
            for name, digest in subject["bindings"].items():
                layer = e1 if name.startswith("E1/") else e2
                data = verify(member(layer, name.removeprefix("E1/")), digest, name)
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
    return subject["bindings"]


def deny_network_and_children(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system", "os.spawn", "os.startfile")):
        raise PermissionError(event)


def evaluate(root, runtime, output):
    if sys.version_info[:3] != (3, 14, 10) or not sys.flags.isolated or sys.flags.optimize:
        raise RuntimeError("Expected isolated unoptimized G1 interpreter")
    sys.addaudithook(deny_network_and_children)
    home = Path(sys.executable).resolve().parent
    with zipfile.ZipFile(io.BytesIO(verify(runtime.read_bytes(), RUNTIME, "runtime"))) as official:
        files = [f for f in official.infolist() if not f.is_dir()]
        if {p.relative_to(home).as_posix() for p in home.rglob("*") if p.is_file()} != {f.filename for f in files}:
            raise ValueError("Runtime file inventory differs from official G1 archive")
        for item in files:
            verify((home / item.filename).read_bytes(), hashlib.sha256(official.read(item)).hexdigest(), item.filename)
    subject = json.loads(verify((root / "subject.json").read_bytes(), G1, "G1-r1"))
    for name, digest in subject["bindings"].items():
        verify((root / name).read_bytes(), digest, name)
    spec = importlib.util.spec_from_file_location("signed_checker", root / "evaluation/check.py")
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checker.main(root, root / "E1", output / "scorer")
    result = json.loads((output / "scorer/results.json").read_bytes())
    if result != json.loads(verify((root / "coverage.json").read_bytes(), COVERAGE, "coverage")):
        raise ValueError("Scorer output differs from G1 coverage")
    evidence = root / "context/evidence"
    truth = {row["case"]: row["gold"] for row in json.loads((evidence / "fixtures.json").read_bytes())}
    with gzip.open(evidence / "responses.jsonl.gz", "rb") as src, (output / "observations.jsonl").open("x", encoding="utf8") as dest:
        for line_number, raw in enumerate(src, 1):
            row = json.loads(raw)
            receipt = dict(case=row["case"], arm=row["arm"], seed=row["seed"], expected=truth[row["case"]],
                           actual=row["output"], correct=row["output"] == truth[row["case"]],
                           source_line=line_number, line_sha256=hashlib.sha256(raw).hexdigest())
            dest.write(json.dumps(receipt, ensure_ascii=False) + "\n")
    modules = {name: name in sys.modules for name in ("http.cookiejar", "ssl", "sqlite3")}
    if any(modules.values()):
        raise RuntimeError("Modules outside the G1 load boundary")
    return json.dumps(dict(python=sys.version, verified_runtime_files=len(files), forbidden_modules=modules))


def replay(archive, runtime, output):
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="eaief-w12-") as tmp:
        root = Path(tmp)
        bindings = stage(archive.read_bytes(), root)
        with zipfile.ZipFile(io.BytesIO(verify(runtime.read_bytes(), RUNTIME, "runtime"))) as z:
            z.extractall(root / "abi")
        command = [str(root / "abi/python.exe"), "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()),
                   "worker", str(root), str(runtime.resolve()), str(output.resolve())]
        run = subprocess.run(command, capture_output=True)
        (output / "stdout.txt").write_bytes(run.stdout)
        (output / "stderr.txt").write_bytes(run.stderr)
        record = dict(task="W12-T01", scope="A14-G", archive_sha256=E3, subject_sha256=G1,
                      runtime_zip_sha256=RUNTIME, bindings=bindings, command=command, returncode=run.returncode,
                      wrapper_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        (output / "manifest.json").write_text(json.dumps(record, indent=2), encoding="utf8")
        run.check_returncode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    outer = commands.add_parser("run")
    for field in ("archive", "runtime", "output"):
        outer.add_argument(field, type=Path)
    inner = commands.add_parser("worker")
    for field in ("root", "runtime", "output"):
        inner.add_argument(field, type=Path)
    args = parser.parse_args()
    if args.action == "run":
        replay(args.archive, args.runtime, args.output)
    else:
        print(evaluate(args.root, args.runtime, args.output))
