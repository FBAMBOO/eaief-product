"""Build a reproducible, offline source candidate for the Windows SIM workspace."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "integrations/20261126/W12-T08-context-v2"
DISPATCH = ROOT / "evidence/admission/project-development/dispatch"


def read(path):
    return json.loads(path.read_bytes())


def files():
    result = set()
    for source in ("src", "adapters", "contracts", "ops/deploy", "integrations/20261130/analysis-cases",
                   "integrations/20261130/analysis-workspace", "integrations/20261130/context-inspector",
                   "integrations/20261130/work-orders"):
        for p in (ROOT / source).rglob("*"):
            if p.is_file() and p.suffix in {".py",".sql",".js",".css",".html",".json",".md"}:
                result.add(p)
    result.update(ROOT / name for name in ("ops/open_workspace.ps1", "ops/open_workspace.py","ops/unpack.py",
                                          "tests/system/distribution_views.py",
                                          "tests/context/native_model.py","tests/benchmark/synthesis/sim_sources.py", "tests/catalog/source_fixture.py",
                                          "evidence/W08-T02/attempt-003/source-base.bundle",
                                          "evidence/W08-T02/attempt-003/manifest.json",
                                          "evidence/X-SCOPE-W12-T03/attempt-001/registered-inputs.json",
                                          "evidence/X-SCOPE-W12-T03/attempt-001/receipts.jsonl",
                                          "evidence/X-SCOPE-W12-T03/attempt-001/event-source.json"))
    matrix = ROOT / "evidence/isolated-development/20261130/analysis/matrix-business-001"
    result.update(matrix / name for name in ("manifest.json","registration.json","bindings.sqlite"))
    result.update(ROOT / "evidence" / card / run / "observations.json" for card,run in
                  (("W12-T05","local-sim-case01-004"),("W12-T06","local-sim-case02-004")))
    result.update(BASE / name for name in ("build.json","launch.py","overlay.zip"))
    result.update(ROOT / name for name in read(BASE / "build.json")["base_components"])
    pointer = DISPATCH / "current.json"
    registry = DISPATCH / read(pointer)["registry"]["path"]
    result.update((pointer, registry))
    for key, record in read(registry)["records"].items():
        if key.startswith("W11-U") and record["status"] == "ACCEPTED":
            ref = record["evidence"]["subject"]
            p = DISPATCH / ref["path"]
            assert sha256(p.read_bytes()).hexdigest() == ref["sha256"]
            result.add(p)
            for name in read(p)["components"]:
                if name.startswith("src/eaief/ui/") or (name.startswith("tests/ui/") and name.endswith("_fixture.py")):
                    result.add(ROOT / name)
    return sorted(result)


def put(z, name, content):
    entry = ZipInfo(name, (2026,11,30,0,0,0))
    entry.compress_type = ZIP_DEFLATED
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    z.writestr(entry, content)


def build(output):
    inventory = {}
    with ZipFile(output, "x") as z:
        for path in files():
            name = path.resolve().relative_to(ROOT).as_posix()
            data = path.read_bytes()
            put(z, name, data)
            inventory[name] = sha256(data).hexdigest()
        put(z, "README.md", (ROOT / "ops/isolated_candidate.md").read_bytes())
        inventory["README.md"] = sha256((ROOT/"ops/isolated_candidate.md").read_bytes()).hexdigest()
        put(z, "inventory.json", (json.dumps(inventory,indent=2,sort_keys=True)+"\n").encode())
    with ZipFile(output) as z:
        assert z.testzip() is None and set(z.namelist()) == set(inventory) | {"inventory.json"}
        assert all(sha256(z.read(k)).hexdigest() == p for k,p in inventory.items())
    print(len(inventory), sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output.resolve())
