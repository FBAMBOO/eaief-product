"""Record the bounded discovery wallets and the source-side query files before fixture teardown."""
from contextlib import closing
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_case_cards as cards
ROOT=cards.ROOT
OUT=cards.OUT/"W12-A07-016-r2"/"checkpoint"

def execute(home,target):
    script=home/cards.FIXTURES[0]
    main=runpy.run_path(str(script))["main"]
    class Capture(TemporaryDirectory):
        def __exit__(self,*error):
            try:
                wallet={}
                for name in ("gate-observations","race","crash"):
                    path=Path(self.name)/(name+".sqlite")
                    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
                        wallet[name]=dict(reservations=[dict(budget=k,key=json.loads(q),details=json.loads(d)) for k,q,d in db.execute("select * from reserves")],
                            checkpoints=[dict(sequence=s,receipt=r,result=json.loads(data)) for s,r,data in db.execute("select * from probes")])
                witness={k:(Path(self.name)/(k+".witness")).read_text().splitlines() for k in ("race","crash")}
                cards.atomic(OUT/(target+"-ledger.json"),cards.encoded(dict(wallet=wallet,witness=witness)))
            finally:super().__exit__(*error)
    main.__globals__["TemporaryDirectory"]=Capture
    main(OUT/target)

def run():
    OUT.mkdir(exist_ok=True)
    protocol=OUT/"protocol.json"
    plan=dict(registered_at=json.loads(protocol.read_bytes())["registered_at"] if protocol.exists() else cards.now(),
        candidate=cards.ref(cards.CANDIDATE),base=cards.ref(OUT.parent/"protocol.json"),driver=cards.ref(Path(__file__).resolve()),
        plan="Run each designated case in its own fresh host. Before teardown independently reopen physical budget reservations and probe checkpoints and read the source-side query witness files. Preserve charged units, reservation key and registered stop reason.")
    if protocol.exists():assert json.loads(protocol.read_bytes())==plan
    else:cards.atomic(protocol,cards.encoded(plan))
    entries=[]
    cards.candidate_env.CANDIDATE=cards.CANDIDATE
    with TemporaryDirectory(prefix="e3ch-") as tmp:
        home=Path(tmp).resolve();cards.candidate_env.stage(home,"trial")
        for name in cards.FIXTURES:
            p=home/name
            if not p.exists():p.parent.mkdir(parents=True,exist_ok=True);os.link(ROOT/name,p)
        for target in ("T-AC07-P","T-AC07-N","T-AC07-R"):
            if not (OUT/(target+"-ledger.json")).exists():
                start=cards.now()
                cp=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",__file__,home,target],cwd=home,capture_output=True)
                cards.atomic(OUT/(target+"-operation.json"),cards.encoded(dict(start=start,end=cards.now(),code=cp.returncode,stderr=cp.stderr.decode("utf8","replace"))))
                if cp.returncode:raise RuntimeError(cp.stderr.decode("utf8","replace")[-800:])
            ledger=OUT/(target+"-ledger.json");data=json.loads(ledger.read_bytes())
            primary={"T-AC07-P":"gate-observations","T-AC07-N":"race","T-AC07-R":"crash"}[target]
            wallet=data["wallet"][primary]
            assert len(wallet["reservations"])==1 and wallet["reservations"][0]["details"]["reserved"]["calls"]==1
            if primary in data["witness"]:assert data["witness"][primary]==["source-metadata-query"]
            assert wallet["checkpoints"] and all(c["result"]["outcome"]=="blocked" for c in wallet["checkpoints"])
            entries.append(dict(target=target,primary=primary,raw=cards.ref(ledger),operation=cards.ref(OUT/(target+"-operation.json"))))
    cards.atomic(OUT/"result.json",cards.encoded(dict(protocol=cards.ref(protocol),rows=entries)))
if __name__=="__main__":
    if len(sys.argv)==3:execute(Path(sys.argv[1]),sys.argv[2])
    else:run()
