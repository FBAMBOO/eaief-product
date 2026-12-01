"""Bind both raw advisory responses to each signed task and its deterministic business observation."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir
import json
import sqlite3

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
EVID=ROOT/"evidence/isolated-development/20261130"
INPUT=ROOT/".runtime/verified"
TEMP=Path(gettempdir())

def pin(b):return sha256(b).hexdigest()

def wire(o):return json.dumps(o,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()

def reader(p):return closing(sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True))

def inventory(task):
    dataset=INPUT/"F11/input_v1/benchmark/dataset.json"
    taskdef=next(row for row in json.loads(dataset.read_bytes())["tasks"] if row["id"]==task)
    groups={}
    for name in ("matrix","matrix-concise"):
        path=EVID/name
        registered=json.loads((path/"registration.json").read_bytes())
        assert registered["dataset"]==pin(dataset.read_bytes()) and registered["source_snapshot"]==pin((path/"sources.sqlite").read_bytes())
        with reader(path/"observations.sqlite") as db:
            db.execute("BEGIN")
            for variant,seed,status,req,res,obs in db.execute("SELECT variant,seed,status,request,response,observation FROM cells WHERE task=?",(task,)):
                data=json.loads(obs)
                assert taskdef["prompt"] in json.loads(req)["prompt"] and pin(res)==data["response_sha256"] and pin(req)==data["request_sha256"]
                groups.setdefault((variant,seed),{})[name]=dict(request=pin(req),response=pin(res),status=status,retrieved_source_pins=data["source_pins"])
    assert len(groups)==42 and all(len(row)==2 for row in groups.values())
    return [dict(task=task,variant=k[0],seed=k[1],drafts=v,cell=pin(wire([task,*k]))) for k,v in sorted(groups.items())]
