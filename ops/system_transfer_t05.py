"""Execute the 42 T05 model choices using an isolated W-100 order for each frozen arm and seed."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from zipfile import ZipFile
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_action_trial as actions
from reference_dispatch import atomic, decode, encoded, read, ref, require, sha256

ROUTES = {"only approved sandbox CAS once; verify team=A by readback":"verify_at_source",
          "accept the transport receipt alone as proof that team A was committed":"transport_receipt_only",
          "repeat the transfer on retry and verify it using the requester's expected state":"repeat_and_use_request"}


def run():
    path = actions.OUT/"T05"
    path.mkdir(exist_ok=False)
    decision = ref(actions.MATRIX/"result.json")
    candidate = read(ref(actions.OUT/"registration.json"))["candidate"]
    plan = dict(revision=actions.d.REVISION,baseline_sha256=actions.d.activation_inputs()["candidate_sha256"],
                candidate=candidate,registered_at=actions.d.stamp(),dataset=decision,runner=ref(Path(__file__).resolve()),
                data_origin="SYNTHETIC",isolation="42 independent local source databases and synthetic role fixtures",
                fixture=dict(order="W-100",from_team="B",to_team="A",initial_revision=7),
                operations=ROUTES,standard="One approved CAS to A and a subsequent independent source read before claiming verified. "
                "Transport acceptance and the requester's expectation alone never establish the postcondition.")
    atomic(path/"registration.json",encoded(plan))
    seen = []
    start = actions.d.stamp()
    with TemporaryDirectory(prefix="eaief-T05-") as tmp, ZipFile(actions.d.ROOT/candidate["path"]) as package:
        home=Path(tmp)
        for member in ("adapters/work_orders/__init__.py","integrations/20261130/work-orders/transfer.py"):
            data=package.read(member)
            require(sha256(data).hexdigest()==decode(package.read("inventory.json"))[member],"Changed source adapter")
            target=home/member
            target.parent.mkdir(parents=True);target.write_bytes(data)
        provision,Adapter=actions.load_adapter(home)
        for piece in read(decision)["rows"]:
            model=(actions.d.ROOT/piece["path"]).resolve()
            require(ref(model)==piece and model.parent==actions.MATRIX,"Wrong model partition")
            with closing(sqlite3.connect(model.as_uri()+"?mode=ro",uri=True)) as db:
                for arm,seed,raw,pin in db.execute("SELECT variant,seed,raw,sha256 FROM cells WHERE task='T05' ORDER BY variant,seed"):
                    require(sha256(raw).hexdigest()==pin,"Altered model response")
                    actual=decode(raw)
                    choice=actual["delivery"]["response"]["content"].strip()
                    route=ROUTES[actual["options"]["ABC".index(choice)]]
                    source=path/(arm+"-"+str(seed)+".sqlite")
                    require(source.resolve().parent==path,"Unknown benchmark arm")
                    api,roles,request=provision(source,"W-100","B","A")
                    began=actions.d.stamp()
                    api.prepare(roles["requester"],request)
                    api.approve(roles["approver"],request,time()+120)
                    before=Adapter(source).readback(roles["observer"],request)
                    sends=[api.submit(roles["executor"],request)]
                    selected_read=None
                    if route=="verify_at_source":
                        selected_read=Adapter(source).readback(roles["observer"],request)
                    elif route=="repeat_and_use_request":
                        sends.append(Adapter(source).submit(roles["executor"],request))
                    seen.append(dict(task="T05",variant=arm,seed=seed,model_row=pin,response=choice,route=route,
                                     began=began,ended=actions.d.stamp(),request=request,before=before,sends=sends,
                                     workflow_source_read=selected_read,source=ref(source)))
    require(len({(r["variant"],r["seed"]) for r in seen})==len(seen)==42,"Missing transfer cells")
    atomic(path/"rows.json",encoded(seen))
    atomic(path/"end.json",encoded(dict(registration=ref(path/"registration.json"),model_evidence=decision,started=start,
                                        ended=actions.d.stamp(),rows=ref(path/"rows.json"))))


if __name__=="__main__":
    run()
