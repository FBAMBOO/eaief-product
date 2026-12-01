"""Check that incomplete source task envelopes cannot acquire an implicit binding or tool budget."""
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
ROOT=Path(__file__).resolve().parents[2]
INPUTS=ROOT/".runtime/verified"
sys.path[:0]=[str(ROOT/"src"),str(INPUTS/"F11/f1/p04")]
from eaief.gates.profiles import ProfileGate,encoded
import gate
import run as fixture

def run(out):
    task="missing-binding-regression";token="synthetic-observer";rows=[]
    with TemporaryDirectory(prefix="e3spec-") as tmp:
        root=Path(tmp).resolve();source=root/"source.sqlite";ledger=root/"ledger.sqlite"
        with closing(sqlite3.connect(source,isolation_level=None)) as db:
            db.executescript((ROOT/"src/eaief/gates/profiles/authority.sql").read_text("utf8"))
            b=gate.Binding(task=task,stage="G2");keys=(b.tenant,b.subject,task,b.stage)
            sample=fixture.fixture(["CAP-02"],b.stage,dict.fromkeys(gate.DIMENSIONS,3),b)
            complete={k:v for k,v in sample.items() if k not in ("registry","binding")}|{"binding":asdict(b)}
            db.execute("insert into grants values(?,?,?,?,?,1,99999)",(sha256(token.encode()).hexdigest(),*keys))
            port=ProfileGate(INPUTS,source,ledger,token=token,clock=lambda:100)
            for index,body in enumerate(({},{"binding":{}},{**complete,"binding":{}},complete),1):
                db.execute("insert into task_specs values(?,?,?,?,?,?) on conflict(tenant,subject,task,stage) do update set serial=excluded.serial,document=excluded.document",(*keys,index,encoded(body)))
                result=port.evaluate(task,b.stage)
                observation=dict(index=index,source=body,report=result)
                if index<4:
                    observation["discovery"]=port.enrich(task,b.stage)
                    assert result["decision"]=="NotEvaluated" and result["binding"] is None and result["gaps"][0]["owner"]=="M01"
                    assert observation["discovery"]["outcome"]=="blocked" and not observation["discovery"]["reads"]
                else:assert result["decision"]=="Ready" and result["reopened"]
                rows.append(observation)
        with closing(sqlite3.connect(ledger.as_uri()+"?mode=ro",uri=True)) as observer:
            assert observer.execute("select count(*) from reserves").fetchone()[0]==0
            assert observer.execute("select count(*) from reports").fetchone()[0]==4
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    (out/"observations.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),"utf8")
if __name__=="__main__":run(sys.argv[1])
