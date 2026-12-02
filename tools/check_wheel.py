"""Check the published wheel's contents independently of the build configuration."""

from pathlib import Path, PurePosixPath
from zipfile import ZipFile


def check_wheel(wheel: Path) -> int:
    """Return the member count or raise ValueError with the unexpected or missing path."""
    project, release, _ = wheel.name.split("-", 2)
    metadata = f"{project}-{release}.dist-info"
    with ZipFile(wheel) as archive:
        names = archive.namelist()
    for name in names:
        parts = PurePosixPath(name).parts
        if (
            not parts
            or parts[0] not in {"eaief", metadata}
            or set(parts) & {"docs", "tests", "legacy", "datasets", ".."}
        ):
            raise ValueError(f"Unexpected wheel member: {name}")
    required = {
        "eaief/__init__.py",
        "eaief/kernel/__init__.py",
        "eaief/model/data/payloads.json",
        "eaief/model/data/source_document.json",
        "eaief/model/data/catalogue_payloads.json",
        "eaief/ports/testing/__init__.py",
        "eaief/adapters/storage/migrations/env.py",
        "eaief/adapters/storage/migrations/versions/initial.py",
        "eaief/adapters/storage/migrations/versions/policy_identity.py",
        "eaief/services/policy/default.yaml",
        "eaief/adapters/policy/decision.rego",
        "eaief/py.typed",
        f"{metadata}/entry_points.txt",
        f"{metadata}/METADATA",
    }
    if missing := required.difference(names):
        raise ValueError(f"Missing wheel members: {sorted(missing)}")
    return len(names)


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    wheel = parser.parse_args().wheel
    print(f"{wheel.name}: {check_wheel(wheel)} package and metadata entries")
