"""Check a candidate against the newest reachable tagged release that published v3 contracts."""

import json
import subprocess
import sys
from pathlib import Path

from packaging.version import InvalidVersion, Version

from eaief.model.contracts import BUNDLE, compatibility, read_bundle

ROOT = Path(__file__).resolve().parents[1]
BUNDLE_PATH = Path("contracts", "v3", BUNDLE)


def latest_release(root: Path) -> tuple[str, dict] | None:
    """Find the newest stable distribution tag with a published v3 bundle on this history."""
    tags = subprocess.check_output(["git", "tag", "--merged", "HEAD"], cwd=root, encoding="utf-8")
    versions = []
    for tag in tags.splitlines():
        try:
            version = Version(tag.removeprefix("v"))
        except InvalidVersion:
            continue
        if not version.is_prerelease and not version.is_devrelease:
            versions.append((version, tag))
    for _, tag in sorted(versions, reverse=True):
        exists = subprocess.check_output(
            ["git", "ls-tree", "--name-only", tag, "--", BUNDLE_PATH.as_posix()], cwd=root
        )
        if exists.strip():
            raw = subprocess.check_output(
                ["git", "show", f"{tag}:{BUNDLE_PATH.as_posix()}"], cwd=root
            )
            return tag, json.loads(raw)
    return None


def main(root: Path = ROOT) -> int:
    """Print the baseline and verdict. Refuse a breaking change without a version increase."""
    candidate = read_bundle(root / BUNDLE_PATH)
    previous = latest_release(root)
    if previous is None:
        print("No reachable stable release has published a v3 schema bundle.")
        return 0
    tag, baseline = previous
    old_version, new_version = (
        baseline.get("x-contract-version"),
        candidate.get("x-contract-version"),
    )
    if type(old_version) is not int or type(new_version) is not int or new_version < old_version:
        print(f"{tag}: invalid contract version progression.")
        return 1
    verdict = compatibility(baseline, candidate)
    print(f"{tag}: {verdict}, contract version {old_version} -> {new_version}.")
    return int(verdict == "breaking" and new_version == old_version)


if __name__ == "__main__":
    sys.exit(main())
