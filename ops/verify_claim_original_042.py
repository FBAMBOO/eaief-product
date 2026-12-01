"""Independently recompute the frozen task-cluster margin for original raw and delivered outcomes."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_claim_replay_042 import AREA,checked,read,ref
from verify_line_trial_disposition_041 import compare
from verify_system_root_causes_025 import immutable


def verify(attempt):
    p=AREA/"original-replay"/attempt
    seal=ref(p/"end.json");end=read(checked(seal));assert end["code"]==0
    reg=read(checked(end["registration"])); assert reg["verifier"]==ref(Path(__file__).resolve())
    for pin in [reg["program"],reg["candidate"],reg["subject"],reg["grade"],reg["prior"],*end["raw"]]:checked(pin)
    g=read(checked(reg["grade"]))
    old={(r["task"],r["mode"],r["arm"],r["seed"]):r for r in g["keys"]}
    outputs=[json.loads(line) for line in (p/"returned.jsonl").read_bytes().splitlines()]
    assert len(outputs)==288 and {tuple(r[k] for k in ("task","mode","arm","seed")) for r in outputs}==set(old)
    panels={}
    for mode in ("fixed","free"):
        panels[mode]={}
        subset=[r for r in outputs if r["mode"]==mode]
        for key in ("raw","delivered"):
            data=[]
            for r in subset:
                original=old[r["task"],mode,r["arm"],r["seed"]]
                assert r["raw"]==original["actual"]
                data.append((r["task"],r["task"],r["seed"],r["arm"],r[key]==original["expected"]))
            panels[mode][key]=compare(data,24)
    return immutable(p/"independent-review.json",dict(program=reg["verifier"],seal=seal,original=reg["grade"],
        candidate=reg["candidate"],panels=panels,native_inferences=0,identical_native_requests=len(outputs),
        returned_response_unchanged=sum(r["identical_response"] for r in outputs),
        held=sum(r["status"]=="pending_verification" for r in outputs)))


if __name__=="__main__":print(verify(sys.argv[1]))
