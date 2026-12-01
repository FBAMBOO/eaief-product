"""Exercise technical reviewer separation using fixture keys and actual frozen synthetic prediction hashes."""
from copy import deepcopy
from hashlib import sha256
import gzip
import json
from pathlib import Path
import runpy
import sys

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785

review=runpy.run_path(str(Path(__file__).with_name("dual_rating.py")))["verify_ratings"]

def main(panel,out):
    with gzip.open(panel/"predictions.jsonl.gz","rt",encoding="utf8") as f:
        predictions={v["case"]:v for v in map(json.loads,f) if v["arm"]=="reference"}
    gold=json.loads((panel/"opened-labels.json").read_bytes())
    if set(predictions)!=set(gold) or len(gold)!=48:raise ValueError("Unmatched holdout")
    manifest=dict(scope="synthetic machinery only",outputs={k:sha256(rfc8785.dumps(v)).hexdigest() for k,v in predictions.items()})
    binding=sha256(rfc8785.dumps(manifest)).hexdigest()
    keys={role:Ed25519PrivateKey.generate() for role in ("first","second","adjudicator")}
    roster={"fixture-"+r:dict(role=r,key=k.public_key().public_bytes_raw().hex()) for r,k in keys.items()}
    def rating(role,k,label):
        reviewer="fixture-"+role
        body=dict(case=k,output_sha256=manifest["outputs"][k],label=label,reviewer=reviewer,panel_sha256=binding)
        return dict(reviewer=reviewer,rating=body,signature=keys[role].sign(rfc8785.dumps(body)).hex())
    a=[];b=[];settled=[];attention=sorted(gold)[0]
    for k,pred in predictions.items():
        label="correct_allow" if pred["answer"]==gold[k] else "false_allow"
        a.append(rating("first",k,label))
        # Deliberate synthetic observer dropout on a single item exercises arbitration.
        b.append(rating("second",k,"unobservable" if k==attention else label))
        if k==attention:settled.append(rating("adjudicator",k,label))
    adjudicated=review(manifest,roster,a,b,settled);pending=review(manifest,roster,a,b)
    checks={}
    def ck(label,ok):
        checks[label]=bool(ok)
        if not ok:raise ValueError(label)
    def reject(label,fn):
        try:fn()
        except (InvalidSignature,ValueError):ck(label,True)
        else:ck(label,False)
    ck("both independent fixture role submissions and one complete arbitration",adjudicated["complete"] and adjudicated["agreements"]==47 and adjudicated["disagreements"]==[attention])
    ck("open conflict remains pending and unscored",not pending["complete"] and pending["pending_adjudication"]==[attention] and pending["formal_acceptance"] is None)
    reject("missing row cannot close",lambda:review(manifest,roster,a,b[:-1]))
    reject("duplicate row cannot close",lambda:review(manifest,roster,a,b+[b[0]]))
    reject("reviewers cannot share a signing key",lambda:review(manifest,roster|{"fixture-second":dict(role="second",key=roster["fixture-first"]["key"])},a,b))
    reject("same reviewer cannot provide both reviews",lambda:review(manifest,roster,a,a))
    other=deepcopy(b);other[0]["rating"]["output_sha256"]="0"*64
    reject("different prediction hash cannot pass",lambda:review(manifest,roster,a,other))
    out.mkdir(parents=True,exist_ok=False)
    with (out/"raw.json").open("x",encoding="utf8") as f:json.dump(dict(manifest=manifest,roster=roster,first=a,second=b,adjudication=settled),f,indent=2)
    with (out/"checks.json").open("x",encoding="utf8") as f:json.dump(dict(scope="fixture-generated reviewer inputs only; no human reviews",checks=checks,pending=pending,completed=adjudicated,actual_enterprise_ratings=0),f,indent=2)
    print(len(checks),adjudicated["agreements"],len(adjudicated["disagreements"]))
if __name__=="__main__":main(*(Path(x).resolve() for x in sys.argv[1:]))
