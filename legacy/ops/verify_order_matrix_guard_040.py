"""Exercise the actual 036 admission, execution and worker entry points on the frozen failed screen."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_order_matrix_040 import AREA,HERE,SELF as DRIVER,admit,run,status,worker
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()


def negatives():
    assert status()["matrix_status"]=="HOLD"
    attempted=[]
    def observe(event,args):
        if event=="subprocess.Popen":
            attempted.append(str(args[0]))
            raise AssertionError("An ineligible run attempted to launch a process")
    sys.addaudithook(observe)
    decisions={}
    for name,fn in (("admit",admit),("run",run),("worker",lambda:worker("fixed",HERE,0))):
        try:
            fn()
        except PermissionError as exc:
            decisions[name]=str(exc)
        else:
            raise AssertionError("Ineligible "+name+" entry accepted")
    assert not attempted and len(set(decisions.values()))==1 and list(decisions.values())[0].startswith("036/7B development did not pass")
    assert not any((HERE/k).exists() for k in ("qualification.json","registration.json","end.json","fixed","free"))
    print(json.dumps(dict(decisions=decisions,processes_attempted=attempted,new_receivers=0)))


def verify():
    screen=ref(AREA/"development/review.json");d=read(checked(screen))
    assert not d["eligible"] and not all(d["criteria"].values())
    tested=subprocess.run([sys.executable,"-I","-B","-X","utf8",SELF,"isolated"],capture_output=True,check=True)
    return immutable(HERE/"admission-hold.json",dict(program=ref(SELF),driver=ref(DRIVER),candidate=d["candidate"],
        subject=d["subject"],development=screen,criteria=d["criteria"],outcome=json.loads(tested.stdout),
        registered_qualification_blind=ref(AREA/"transfer/blind/commitment.json"),
        rule="The qualification holdout, full original, and independent diagnostic retain their own subject and evidence roles. A diagnostic result cannot convert this frozen failed screen into a matrix admission."))


if __name__=="__main__":
    if sys.argv[1:]==["isolated"]:negatives()
    else:print(verify())
