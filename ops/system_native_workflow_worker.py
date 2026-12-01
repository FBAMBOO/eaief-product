"""Act on one current installed short workflow and exit only at a registered native commit boundary."""
from contextlib import closing,contextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys

def run(home,options):
    sys.path[:0]=[str(home/"src"),str(home/"tests/workflow")]
    import rfc8785
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from eaief.audit import AuditPort
    from eaief.workflow import ShortWorkflow
    from short_worker import Sink
    key=Ed25519PrivateKey.from_private_bytes(bytes.fromhex(options["key"]))
    task=options["task"];phase=options["phase"];cut=options["cut"] if phase=="cut" else ""
    cfg=options["roles"];sink=options["sink"]
    stage={"submit":"running","observe":"validating","complete":"completed"}
    def die(point):
        if cut==point:os._exit(70)
    class Port(AuditPort):
        action=""
        @contextmanager
        def _connection(self,role):
            variable=stage.get(self.action)
            with super()._connection(role) as db:
                yield db
                if variable:die("before_"+variable)
            if variable:die("after_"+variable)
    class ObservedSink(Sink):
        def put(self,proof):
            with closing(sqlite3.connect(self.path,timeout=30)) as db,db:
                db.execute("INSERT OR IGNORE INTO effects VALUES(?,?,?,?)",(proof["tenant"],proof["event_id"],proof["digest"],self.key.sign(rfc8785.dumps(proof))))
                die("before_source_commit")
            die("after_source_commit")
    port=Port(*cfg["native"]);flow=ShortWorkflow(port,"source",key.public_key())
    delivery=AuditPort(*cfg["delivery"],receipt_key=key.public_key(),receiver=ObservedSink(sink,key))
    def apply(action,revision,fence,suffix=None):
        port.action=action
        return flow.apply(task_id=task,command_id=task+"-"+(suffix or action),action=action,revision=revision,fence=fence,gate_revision=1)
    stale=None;unverified=[]
    if phase=="cut":
        state=apply("create",0,0)
        for act in ("scope","enrich","plan","ready","acquire"):state=apply(act,state["revision"],state["fence"])
    else:
        state=flow.resume(task,1);old=state["fence"]
        if state["task"]!="completed":state=apply("acquire",state["revision"],old,"recovery-generation")
        try:apply("acquire",state["revision"],old,"retired-generation")
        except ValueError:stale=False
        else:raise AssertionError("Retired generation accepted")
    if state["step"]=="ready":state=apply("submit",state["revision"],state["fence"])
    if state["operation"]=="submitted":
        if phase=="resume":
            # A lost reply is an uncertain source effect. The operation cannot complete on the request's expectation.
            state=apply("mark_unknown",state["revision"],state["fence"])
            unverified.append(state["operation"])
            state=apply("reconcile",state["revision"],state["fence"])
            unverified.append(state["operation"])
        assert delivery.deliver(state["submitted_event"])=="acknowledged"
        state=apply("observe",state["revision"],state["fence"])
    if state["operation"]=="business_completed":state=apply("complete",state["revision"],state["fence"])
    if phase=="cut":raise AssertionError("Registered commit boundary was not reached")
    assert state["task"]=="completed" and state["operation"]=="verified" and state["spent"]==1
    print(json.dumps(dict(task=task,state=state,old_fence_accepted=stale,uncertainty=unverified,pid=os.getpid())))

if __name__=="__main__":run(Path(sys.argv[1]),json.load(sys.stdin))

