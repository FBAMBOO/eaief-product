"""Link postconditions to the closed current matrix database rather than a live path alone."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import gzip
import json
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_impacted_024 as post
f=post.f


def confirm(group):
    out=post.area(group)
    summary=f.read(out/"result.json");assert summary["candidate"]==f.ref(post.current.PKG)
    matrix=post.current.folder("fixed")/"result.json"
    source=f.read(matrix)
    closed={d["path"]:d for d in source["rows"]}
    assert all(f.ref(f.ROOT/r["path"])==r for r in closed.values())
    by_key={}
    jobs=f.read(out/"jobs.json")
    for old in json.loads(gzip.decompress((out/"current-native-inputs.json.gz").read_bytes())):
        one=closed[old["locator"]];path=f.ROOT/one["path"]
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            actual=db.execute("select raw,sha256 from cells where task=? and variant=? and seed=?",(old["task"],old["variant"],old["seed"])).fetchone()
        assert actual[0]==old["native_raw_utf8"].encode("utf8") and sha256(actual[0]).hexdigest()==actual[1]==old["model_pin"]
        by_key[old["model_pin"]]=one
    links=[]
    for j in jobs:
        raw=out/(j["model_pin"]+".json");v=f.read(raw)
        assert v["selected"]==j["selected"] and v["model_pin"] in by_key
        links.append(dict(task=v["task"],variant=v["variant"],seed=v["seed"],operation=f.ref(raw),native_original=by_key[v["model_pin"]],native_row_sha256=v["model_pin"]))
    assert len(by_key)==len(links)==42
    data=dict(candidate=f.ref(post.current.PKG),matrix=f.ref(matrix),operation=summary["protocol"],results=f.ref(out/"result.json"),driver=f.ref(Path(__file__).resolve()),identical_snapshot_bytes=42,rows=links)
    p=out/"closed-matrix-links.json"
    if p.exists():assert f.read(p)==data
    else:post.once(p,data)


if __name__=="__main__":
    for mode in sys.argv[1:] or ("host","context"):confirm(mode)
