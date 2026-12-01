"""Acquire only the named public model objects, verifying complete content hashes before use."""
import argparse
import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

REV="1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
FILES={"onnx/model_quint8_avx2.onnx":"b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
       "tokenizer.json":"be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"}


def get(dest):
    dest.mkdir(exist_ok=True,parents=True)
    for remote,sha in FILES.items():
        local=dest/Path(remote).name
        if local.exists():
            if hashlib.sha256(local.read_bytes()).hexdigest()!=sha:
                raise ValueError("existing file fails digest: "+str(local))
            continue
        url=f"https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/{REV}/{remote}"
        with urllib.request.urlopen(url,timeout=60) as r:
            body=r.read()
        if hashlib.sha256(body).hexdigest()!=sha:
            raise ValueError("public model digest: "+remote)
        with tempfile.NamedTemporaryFile(dir=dest,delete=False) as tmp:
            tmp.write(body)
        Path(tmp.name).replace(local)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("destination",type=Path)
    get(p.parse_args().destination)
