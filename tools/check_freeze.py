"""Compare Git modes and object IDs in the archive and historical contract copy."""

import subprocess
import sys
from pathlib import Path

TAG = "poc-export-2026-12-01"
KEEP = {".gitattributes", ".gitignore", "AGENTS.md", "docs"}


def entries(tree: str) -> dict[str, bytes]:
    listing = subprocess.check_output(["git", "ls-tree", "-rz", tree])
    result = {}
    for entry in listing.split(b"\0"):
        if entry:
            identity, path = entry.split(b"\t", 1)
            result[path.decode("utf-8")] = identity
    return result


def compare(label: str, expected: dict[str, bytes], observed: dict[str, bytes]) -> list[str]:
    mismatches = sorted(
        k for k in expected.keys() | observed.keys() if expected.get(k) != observed.get(k)
    )
    if not mismatches:
        print(f"{label}: {len(expected)} paths have identical Git modes and object IDs.")
    return [f"{label}: changed, missing or unexpected path: {key}" for key in mismatches]


def main() -> int:
    source = entries(TAG)
    archive = entries("HEAD:legacy")
    expected = {
        ("README.export.md" if key == "README.md" else key): value
        for key, value in source.items()
        if key.split("/")[0] not in KEEP
    }
    del archive["README.md"]
    errors = compare("Frozen export", expected, archive)
    original = entries(f"{TAG}:reference-inputs/F11/contracts")
    copied = entries("HEAD:contracts/v2")
    del copied["README.md"]
    errors += compare("v2 contracts", original, copied)
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    status = main()
    if status == 0:
        # This full-history check can see release tags that shallow matrix checkouts cannot.
        root = Path(__file__).resolve().parents[1]
        status = subprocess.run(
            ["uv", "run", "--locked", "python", "tools/check_contract_release.py"],
            cwd=root,
            check=False,
        ).returncode
    sys.exit(status)
