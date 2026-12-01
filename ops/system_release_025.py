"""Seal the structured selection entry point and its cold-install component pins."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_release_018 import write
from system_release_020 import LOCK, WS
from system_source_acceptance import ROOT, ref, save, now
from system_trace_release import paths

CTX = "src/eaief/context/__init__.py"
CHOICES = "src/eaief/context/choices.py"
_, previous = paths("024")
out, candidate = paths("025")


def build():
    assert ref(previous)["sha256"] == "bd5cc6932f4ed91adc719ddb0bcf5c04669a4f3c1e72de0e5e3339edcb461ce8"
    with ZipFile(previous) as before:
        lock = before.read(LOCK)
        workspace = before.read(WS)
        manifest = json.loads(lock)
        entry = manifest["replacements"][CTX]
        assert entry["development_sha256"] == sha256(before.read(CTX)).hexdigest()
        assert CHOICES not in before.namelist()
    entry["development_sha256"] = ref(ROOT / CTX)["sha256"]
    manifest["added"][CHOICES] = ref(ROOT / CHOICES)["sha256"]
    new_lock = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    old_pin = sha256(lock).hexdigest().encode()
    assert workspace.count(old_pin) == 1
    write(LOCK, lock, new_lock)
    write(WS, workspace, workspace.replace(old_pin, sha256(new_lock).hexdigest().encode()))
    sys.path.insert(0, str(ROOT / "tests/reference_revision/f4"))
    from build import build as bundle
    bundle(candidate.parent, previous, [CTX, CHOICES, LOCK, WS])
    save(out / "impact.json", dict(registered_at=now(), candidate=ref(candidate), parent=ref(previous),
         build=ref(candidate.with_name("build.json")), builder=ref(Path(__file__).resolve()),
         scope="Optional choice_options on authorized grants changes the native decision prompt. Ordinary grants keep their original rendering. Outcome and any dependency reuse require candidate-specific observations."))


if __name__ == "__main__":
    build()
