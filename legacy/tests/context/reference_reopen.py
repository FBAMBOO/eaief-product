"""Verify distinct semantic routes, source identities, and denial before presentation or delivery."""
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"tests/context"))
from context_fixture import authority
from native_model import LocalModel
from ordered_reference import OrderedReference


def run(inputs,pg,runtime,weights,out):
    out.mkdir(parents=True,exist_ok=False)
    public=json.loads((ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json").read_bytes())
    case=next(c for c in public if c["case"]=="2812b1e774dc20")
    task=case["case"];query=case["question"]
    model=LocalModel(inputs,runtime,weights)
    observations=[]
    def check(name,want,actual):
        observations.append(dict(case=name,expected=want,actual=actual,passed=want==actual))
        if want!=actual:raise AssertionError(observations[-1])
    with authority(inputs,pg,out,[case]) as a:
        svc=OrderedReference(a["catalog"],a["gate"],out/"contexts.sqlite",model.tokenize,a["resolve_credential"])
        refs={arm:svc.prepare(task,query,arm) for arm in ("lexical","reference")}
        paths={arm:svc.reopen(ref) for arm,ref in refs.items()}
        check("distinct real context refs",False,refs["lexical"]==refs["reference"])
        check("distinct source sealed semantics",False,paths["lexical"]["semantic_sha256"]==paths["reference"]["semantic_sha256"])
        check("reference resolves its original order",["usage","value"],[d["kind"] for d in paths["reference"]["documents"]])
        check("lexical ranks before building its package",["value","usage"],[d["kind"] for d in paths["lexical"]["documents"]])
        check("same audited model presentation",paths["lexical"]["prompt"],paths["reference"]["prompt"])
        expected={d["evidence_ref"]["id"] for d in paths["reference"]["documents"]}
        check("two distinct physical roots",2,len(expected))
        for d in paths["reference"]["documents"]:
            result=a["catalog"].resolve(d["source_ref"]["id"],"context_item",case["req"]["as_of"],case["req"]["as_of"])
            check("native original "+d["kind"],d["source_sha256"],result["evidence"]["sha256"])
        sv=next(d for d in paths["reference"]["documents"] if d["kind"]=="value")
        entity=sv["source_ref"]["id"]
        old=next(r for r in case["snap"]["items"] if r["text"]==sv["text"])
        a["item"](task,entity,dict(old,tenant="site_east",text="Use days only; do not apply the previously recorded weeks.",unit="days"),2)
        for arm,ref in refs.items():
            before=len(a["receiver"])
            try:svc.deliver(ref);denied=False
            except (ValueError,PermissionError):denied=True
            check(arm+" denies changed input",True,denied)
            check(arm+" no transfer",before,len(a["receiver"]))
        current=svc.prepare(task,query,"reference")
        p=svc.reopen(current)
        check("new reference carries revised unit and explicit negation",True,any(
                d["unit"]=="days" and d["text"] in p["prompt"] and "do not" in d["text"] for d in p["documents"]))
        a["db"].execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant='site_east' AND entity_id=%s AND revision=2",(entity,))
        try:svc.reopen(current);denied=False
        except (ValueError,PermissionError):denied=True
        check("withdrawn native row cannot be restored by presentation order",True,denied)
    path=out/"checks.json"
    path.write_text(json.dumps(observations,indent=2),encoding="utf8")
    print(len(observations),sha256(path.read_bytes()).hexdigest())


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:]))
