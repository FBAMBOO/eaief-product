"""Materialize the two immutable inputs in a new scratch area for local replay."""
import argparse
import hashlib
import io
from pathlib import Path, PurePosixPath
import zipfile


def read(path, expected):
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError(f"Unexpected archive: {path.name}")
    return raw


def unpack(raw, dest):
    dest.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            parts=PurePosixPath(item.filename).parts
            if len(parts)<2 or any(p in (".","..") or ":" in p or "\\" in p or "/" in p for p in parts):
                raise ValueError(item.filename)
            p=dest.joinpath(*parts[1:])
            p.parent.mkdir(parents=True,exist_ok=True)
            with p.open("xb") as file:
                file.write(archive.read(item))


def prepare(plan, release, destination):
    p=read(plan,"2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0")
    r=read(release,"531ae799ed044021be08ec59b2c53cf1e2a739c73465ba38b6976dde7ca03604")
    destination.mkdir(parents=True,exist_ok=False)
    (destination/"independent.zip").write_bytes(r)
    unpack(p,destination/"plan")
    unpack(r,destination/"E3")
    for parent,file,layer,digest in [
        ("E3","EAIEF_F2_E2_zh.zip","E2","fbb3a49d49936a1cfac85e47653532b088c492b5c126f3a2cd4514076a2f1f3b"),
        ("E2","EAIEF_F2_E1_zh.zip","E1","1906621b232397900d246aa738fc6ac2d4f60fab9fe4a3874a9c479cfcfb431e"),
        ("E1","EAIEF_F1.1_zh_frozen.zip","F11","49fcac0a3931c013945f2def666d32de0cd58eb9ebfa7a7b7b87ed69bf71b44d"),
    ]:
        unpack(read(destination/parent/"baseline"/file,digest),destination/layer)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ("plan","release","destination"):
        parser.add_argument(field,type=Path)
    prepare(**vars(parser.parse_args()))
