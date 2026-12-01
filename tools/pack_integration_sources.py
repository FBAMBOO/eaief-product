"""Rebuild an integration bundle from the published source map."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build(bundle, output):
    mapping = json.loads((ROOT / "integrations/bundle-inputs.json").read_bytes())[bundle]
    files = {}
    for name, relative in mapping.items():
        target = PurePosixPath(name)
        source = (ROOT / relative).resolve()
        if target.is_absolute() or ".." in target.parts or not source.is_relative_to(ROOT):
            raise ValueError("Invalid source mapping")
        files[name] = source.read_bytes()
    with output.open("xb") as stream, ZipFile(stream, "w", compression=ZIP_STORED) as archive:
        for name, raw in sorted(files.items()):
            member = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, raw)
    return sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", choices=sorted(json.loads((ROOT / "integrations/bundle-inputs.json").read_bytes())))
    parser.add_argument("output", type=Path, help="New ZIP file in an existing output directory")
    args = parser.parse_args()
    print(build(args.bundle, args.output))
