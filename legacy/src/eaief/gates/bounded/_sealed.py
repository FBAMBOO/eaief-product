"""Isolated child of replay.py; every executed source and input is re-pinned before use."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import time
from zipfile import ZipFile

PINS = {
    "candidate.py":"268ad2e3eef53338f1ade573702efdb29f64e562f470e288ed21ec30ddaaa45f",
    "run.py":"521659fa2b9ea6bb978474893fcf3728b15d50c3e5b2afc9691f491ff4a6b4c3",
    "inputs.json":"801de99aa5a1272d2c3ee5e7501aa9556ec996c93303360d2b55a6e355f49089",
    "gold.json":"a5b6b997eb44ae7ac34f97354ef324658872a7ae87fd3482cdf6028b9ccafac5",
    "mixed_declarations.py":"8ad2f7d2d1bf276777ec4b94c171f67d2edd3979263015f28fa7218ffc96c280"
}

def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result

def bound_input(key, data):
    if key not in PINS or hashlib.sha256(data).hexdigest() != PINS[key]:
        raise PermissionError("Unbound input")

def main(stage, output, archive, runtime):
    if not sys.flags.isolated or sys.flags.optimize or not sys.dont_write_bytecode:
        raise RuntimeError("Use isolated, assertion-enabled, no-bytecode execution")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != "531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604":
        raise PermissionError("Unsigned baseline")
    if hashlib.sha256(runtime.read_bytes()).hexdigest() != "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159":
        raise PermissionError("Unsigned runtime")
    runtime_dir = Path(sys.executable).resolve().parent
    with ZipFile(runtime) as expected:
        names = {member.filename for member in expected.infolist() if not member.is_dir()}
        if names != {p.relative_to(runtime_dir).as_posix() for p in runtime_dir.rglob("*") if p.is_file()}:
            raise PermissionError("Runtime file set differs")
        for name in names:
            if (runtime_dir/name).read_bytes() != expected.read(name):
                raise PermissionError("Runtime bytes differ")
    if sys.version_info[:3] != (3,14,10) or sys.platform != "win32" or struct.calcsize("P") != 8:
        raise RuntimeError("Signed Windows 64-bit 3.14.10 runtime required")
    def offline(event, args):
        if event.startswith(("socket.", "subprocess.", "os.system", "os.spawn", "os.startfile", "os.exec", "ctypes.")):
            raise PermissionError(event)
    sys.addaudithook(offline)
    start = time.perf_counter_ns()
    for key in PINS:
        bound_input(key, (stage/key).read_bytes())
    refused = []
    for key, data in [("enterprise-rules.json", b"[]"), ("inputs.json", b"[]")]:
        try:
            bound_input(key, data)
        except PermissionError:
            refused.append(key)
        else:
            raise RuntimeError("Unexpected admission")
    candidate = stage/"candidate.py"
    load_module(stage/"run.py").test(stage, candidate, PINS["candidate.py"])
    load_module(stage/"mixed_declarations.py").run(candidate, PINS["candidate.py"], output/"mixed.json")
    actual = (stage/"actual.json").read_bytes()
    (output/"norms.json").write_bytes(actual)
    (output/"gold.json").write_bytes((stage/"gold.json").read_bytes())
    norms = json.loads(actual)
    mixed = json.loads((output/"mixed.json").read_bytes())
    if norms["n"] != 24 or norms["passed"] != 24 or len(mixed["cases"]) != 2 or not all(x["pass"] for x in mixed["cases"]):
        raise RuntimeError("Sealed oracle mismatch")
    restricted = [m for m in ("http.cookiejar","ssl","sqlite3") if m in sys.modules]
    if restricted:
        raise RuntimeError("Out-of-scope import")
    (output/"checks.json").write_text(json.dumps({
        "interpreter":sys.version, "elapsed_ns":time.perf_counter_ns()-start,
        "norms":norms["passed"], "mixed":2, "rejected_before_invocation":refused,
        "guard":"network and child processes denied", "forbidden_imports":restricted,
        "business_decision_interface":False
    }, indent=2), encoding="utf8")

if __name__ == "__main__":
    main(*(Path(value) for value in sys.argv[1:]))
