"""Replay the unchanged AC05 negatives with Windows-native process audit argument normalization."""
from pathlib import Path
import json
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_definition_gate as registration
cards=registration.cards
BASE=registration.folder("W12-A05")
OUT=BASE/"windows-observer"
def execute(home):
    original_register=sys.addaudithook
    def observe(callback):
        def dispatch(event,args):
            if event=="subprocess.Popen" and isinstance(args[1],str):
                argv=[w.strip('"') for w in shlex.split(args[1],posix=False)]
                args=(args[0],argv,*args[2:])
            callback(event,args)
        original_register(dispatch)
    sys.addaudithook=observe
    registration.folder=lambda task:OUT
    registration.execute(home,"W12-A05")
def run():
    OUT.mkdir(exist_ok=True);path=OUT/"protocol.json"
    p=dict(registered_at=json.loads(path.read_bytes())["registered_at"] if path.exists() else cards.now(),
        candidate=cards.ref(cards.CANDIDATE),original=cards.ref(BASE/"protocol.json"),setup_failure=cards.ref(BASE/"execution.json"),driver=cards.ref(Path(__file__).resolve()),
        scope="Only the observer position: Windows subprocess.Popen audit emits the full command line as a string. Parse it into argument tokens for the original passive audit observer; keep the same four inputs, product, plan, calls and criterion.")
    if path.exists():assert json.loads(path.read_bytes())==p
    else:cards.atomic(path,cards.encoded(p))
    if (OUT/"result.json").exists():return
    with TemporaryDirectory(prefix="e3floor-") as tmp:
        home=Path(tmp).resolve();cards.candidate_env.CANDIDATE=cards.CANDIDATE;cards.candidate_env.stage(home,"trial")
        start=cards.now();proc=subprocess.run([cards.SERVICE,"-I","-B","-X","utf8",__file__,home],cwd=home,capture_output=True)
        cards.atomic(OUT/"execution.json",cards.encoded(dict(start=start,end=cards.now(),code=proc.returncode,stderr=proc.stderr.decode("utf8","replace"))))
        if proc.returncode:raise RuntimeError(proc.stderr.decode("utf8","replace")[-1000:])
    raw=json.loads((OUT/"raw.json").read_bytes());entries=raw["experiments"]
    cards.atomic(OUT/"result.json",cards.encoded(dict(protocol=cards.ref(path),execution=cards.ref(OUT/"execution.json"),raw=cards.ref(OUT/"raw.json"),
        results=[dict(case=v["name"],assertions=v["criteria"]) for v in entries],passed=all(all(v["criteria"].values()) for v in entries))))
if __name__=="__main__":
    if sys.argv[1:]:execute(Path(sys.argv[1]))
    else:run()
