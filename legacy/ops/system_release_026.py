"""Bind two-period source evidence and its registered resolver to a child of 025."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_release_025 import CTX, LOCK, ROOT, WS, now, paths, ref, save, write

MODULE = "src/eaief/context/rate_comparison.py"


def build():
    _, previous = paths("025")
    out, candidate = paths("026")
    assert ref(previous)["sha256"] == "fcac1feb4f68ee8625974a989a734fafb898bb02fae1753cb33739cca74c5c56"
    with ZipFile(previous) as source:
        lock, workspace = source.read(LOCK), source.read(WS)
        manifest = json.loads(lock)
        assert manifest["replacements"][CTX]["development_sha256"] == sha256(source.read(CTX)).hexdigest()
        assert MODULE not in source.namelist()
    manifest["replacements"][CTX]["development_sha256"] = ref(ROOT / CTX)["sha256"]
    manifest["added"][MODULE] = ref(ROOT / MODULE)["sha256"]
    new_lock = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    old_pin = sha256(lock).hexdigest().encode()
    assert workspace.count(old_pin) == 1
    write(LOCK, lock, new_lock)
    write(WS, workspace, workspace.replace(old_pin, sha256(new_lock).hexdigest().encode()))
    sys.path.insert(0, str(ROOT / "tests/reference_revision/f4"))
    from build import build as bundle
    bundle(candidate.parent, previous, [CTX, MODULE, LOCK, WS])
    save(out / "impact.json", dict(registered_at=now(), candidate=ref(candidate), parent=ref(previous),
         build=ref(candidate.with_name("build.json")), builder=ref(Path(__file__).resolve()),
         scope="Optional typed comparison from a registered two-period grouped source table; paired inputs, rejected incomplete records and native readbacks are qualified separately."))


if __name__ == "__main__":
    build()
