"""Serve the hash-bound E3 v8 parser in its qualified, local vector runtime."""
import hashlib
import json
from importlib.metadata import version
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


PIN = "3432a4802292b5d18467df407d20ae83376b61808ca25d42485a9716c6c7b0d0"


def verify(directory, name, expected):
    raw = (directory/name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Unqualified parser component: " + name)
    if name.startswith("candidate-pin") and name.endswith(".json"):
        for member, digest in json.loads(raw)["files_sha256"].items():
            verify(directory, member, digest)


def serve(inputs, model, scale):
    package=inputs/"E3/p05"
    verify(package,"candidate-pin-v8.json",PIN)
    if sys.version_info[:3]!=(3,12,10):
        raise RuntimeError("Unqualified vector interpreter")
    requirements=(package/"e2/windows-cp312-vector.lock").read_text("utf8").splitlines()
    for line in requirements:
        if line and not line.startswith("#") and "==" in line:
            distribution,required=line.split()[0].split("==",1)
            if version(distribution)!=required:
                raise RuntimeError("Unqualified vector package "+distribution)
    sys.path.insert(0,str(package))
    from engine_v8 import Engine
    with TemporaryDirectory(prefix="eaief-numbered-") as work, Engine(scale,work,model) as engine:
        print(json.dumps({"ready":True,"candidate":PIN}),flush=True)
        for line in sys.stdin:
            data=json.loads(line)
            result=engine.search(data["principal"], data["query"])
            print(json.dumps({k:result[k] for k in ("status","rank","reason")}),flush=True)


if __name__=="__main__":
    serve(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),int(sys.argv[3]))
