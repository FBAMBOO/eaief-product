"""Create a deterministic full reference build from the prior sealed inventory and a reviewed change list."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
from package_isolated import put

BASE = ROOT / "evidence/isolated-development/20261130/product-candidate/EAIEF-SIM.zip"
CHANGED = {"integrations/20261130/analysis-workspace/" + f for f in ["analysis.py", "workspace.py", "README.md"]}


def build(folder):
    folder.mkdir(parents=True, exist_ok=False)
    target = folder / "EAIEF-REF.zip"
    digest = lambda raw: sha256(raw).hexdigest()
    base_pin = digest(BASE.read_bytes())
    assert base_pin == json.loads(BASE.with_name("readback.json").read_bytes())["candidate_sha256"]
    delta = []
    with ZipFile(BASE) as old, ZipFile(target, "x") as new:
        inventory = json.loads(old.read("inventory.json"))
        assert CHANGED <= inventory.keys()
        for name, pin in inventory.items():
            raw = old.read(name)
            assert digest(raw) == pin
            if name in CHANGED:
                raw = (ROOT / name).read_bytes()
                inventory[name] = digest(raw)
                assert inventory[name] != pin
                delta.append({"path": name, "before": pin, "after": inventory[name]})
            put(new, name, raw)
        put(new, "inventory.json", (json.dumps(inventory, sort_keys=True, indent=2) + "\n").encode())
    with ZipFile(target) as z:
        assert set(z.namelist()) == set(inventory) | {"inventory.json"} and z.testzip() is None
        assert all(digest(z.read(name)) == pin for name, pin in inventory.items())
    result = dict(previous=base_pin, candidate_sha256=digest(target.read_bytes()), changed=delta,
                  files=len(inventory), generator_sha256=digest(Path(__file__).read_bytes()))
    (folder / "build.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(result["candidate_sha256"])


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
