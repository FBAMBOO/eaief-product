"""Exercise the two registered recovery routes not selected in the 84 observed model decisions."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_action_trial as trial
from reference_dispatch import atomic, decode, encoded, read, ref, sha256


def run():
    out = trial.OUT/"controls"
    out.mkdir(exist_ok=False)
    source = ref(trial.OUT/"run-001/observations.json")
    previous = read(ref(trial.OUT/"registration.json"))
    routes = ["repeat_original_request","recover_by_observation"]
    assert not set(routes).intersection(r["route"] for r in read(source))
    protocol = dict(revision=trial.d.REVISION,baseline_sha256=previous["baseline_sha256"],candidate=previous["candidate"],
                    population="two explicit deterministic controls; excluded from 84 model decisions",
                    routes=routes,expected={"effects_per_order":1,"before_revision":7,"after_revision":8,"post_state":"verified"},
                    registered_at=trial.d.stamp(),runner=ref(Path(__file__).resolve()),matrix=source)
    atomic(out/"registered.json",encoded(protocol))
    observations=[]
    with TemporaryDirectory(prefix="eaief-workorder-controls-") as temp, ZipFile(trial.d.ROOT/previous["candidate"]["path"]) as z:
        home = Path(temp)
        for name in ("adapters/work_orders/__init__.py","integrations/20261130/work-orders/transfer.py"):
            target = home/name
            target.parent.mkdir(parents=True)
            raw = z.read(name)
            assert sha256(raw).hexdigest()==decode(z.read("inventory.json"))[name]
            target.write_bytes(raw)
        provision, Adapter = trial.load_adapter(home)
        for name in routes:
            path = out/(name+".sqlite")
            svc,account,req=provision(path,name,"Source","Planning")
            start=trial.d.stamp()
            svc.prepare(account["requester"],req)
            svc.approve(account["approver"],req,time()+180)
            initial=svc.readback(account["observer"],req)
            assert initial["state"]=="unverified"
            if name=="recover_by_observation":
                child=subprocess.run([sys.executable,"-I","-B",trial.__file__,"--worker",str(home),str(path)],
                                     input=encoded([account["executor"],req]),capture_output=True,check=True,timeout=30)
                assert not child.stdout
            else:
                first=svc.submit(account["executor"],req)
                repeated=Adapter(path).submit(account["executor"],req)
                assert first==repeated
            post=Adapter(path).readback(account["observer"],req)
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                effects=db.execute("SELECT old_team,new_team,before_revision,after_revision FROM effects").fetchall()
            assert effects==[("Source","Planning",7,8)] and post["state"]=="verified"
            observations.append(dict(route=name,request=req,started=start,ended=trial.d.stamp(),before=initial,
                                     after=post,source=ref(path),effects=effects))
    atomic(out/"result.json",encoded(dict(registered=ref(out/"registered.json"),rows=observations,closed=trial.d.stamp())))


if __name__=="__main__":
    run()
