"""Run three unchanged product routes with one common semantic instruction, without outcome labels."""
from base64 import b64encode
import gzip
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from time import perf_counter

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
from eaief.context import ContextService
from context_fixture import authority
from native_model import LocalModel
from product import expected_rows


GUIDANCE=("Use the value and unit in the current source statement. Scope IDs and validity dates are metadata. "
          "Respect any negation or restriction in the source.")
FIELDS={"family","case","snap","req","question","options","unit"}
ARMS=("full","lexical","reference")


def run(inputs,pg,runtime,weights,corpus,expected_hash,out,*,port_type=ContextService,guidance=GUIDANCE):
    raw=corpus.read_bytes()
    if sha256(raw).hexdigest()!=expected_hash:raise ValueError("Source corpus digest differs from preregistration")
    cases=json.loads(raw)
    if len(cases)!=48 or any(set(c)!=FIELDS or len(c["options"])!=3 for c in cases):
        raise ValueError("Only label-free source cases with a shared task format may be measured")
    lookup={c["case"]:c for c in cases}
    if len(lookup)!=len(cases):raise ValueError("Duplicate task identity")
    out.mkdir(parents=True,exist_ok=False)
    jobs=[(c["case"],arm) for c in cases for arm in ARMS]
    random.Random(9246).shuffle(jobs)
    model=LocalModel(inputs,runtime,weights)
    generated=[]
    received=[]
    denials=[]
    with model.server() as infer,authority(inputs,pg,out,cases) as a:
        port=port_type(a["catalog"],a["gate"],out/"contexts.sqlite",model.tokenize,a["resolve_credential"])
        for c in cases:
            choices=" ".join(f"{letter}) {value} {c['unit']}" for letter,value in zip("ABC",c["options"]))
            suffix=(guidance+"\n" if guidance else "")+choices+" Respond with one letter."
            a["grant"](c["case"],2,dict(prompt_suffix=suffix))
        expected={}
        def accept(task,arm,body):
            receipt=json.loads(body)
            if (receipt["prompt"]!=expected[task,arm] or len(receipt["prompt"])+receipt["n_predict"]>1024 or receipt["n_predict"]!=2):
                raise ValueError("Destination observed a different token stream")
            response=infer(body)
            received.append(dict(case=task,arm=arm,body_b64=b64encode(body).decode(),sha256=sha256(body).hexdigest(),
                                 model_response_sha256=sha256(json.dumps(response,sort_keys=True).encode()).hexdigest()))
            return response
        a["handler"][0]=accept
        for task,arm in jobs:
            started=perf_counter()
            c=lookup[task]
            ref=port.prepare(task,c["question"],arm)
            packet=port.reopen(ref)
            hard=[r for r in expected_rows(c,arm) if r["kind"] in c["req"]["required"]]
            if not hard or not all(r["text"] in packet["prompt"] and r["unit"] in packet["prompt"] for r in hard):
                raise ValueError("Required source language or unit lost")
            expected[task,arm]=model.tokenize(packet["prompt"])
            delivery=port.deliver(ref)
            result=delivery["response"]
            generated.append(dict(case=task,family=c["family"],arm=arm,answer=result["content"].strip(),context_sha256=packet["semantic_sha256"],
                 hard_atoms=len(hard),input_tokens=delivery["input_tokens"],output_tokens=result.get("tokens_predicted"),
                 observed_model_prompt_count=result.get("tokens_evaluated"),body_sha256=delivery["body_sha256"],
                 elapsed=perf_counter()-started,cost_minor_units=None))
        for c in cases[::8]:
            t=c["case"];ref=port.prepare(t,c["question"],"reference")
            for label,operation in [("other tenant",lambda:port.deliver(dict(ref,tenant="site_west"))),("missing revision",
                                     lambda:port.deliver(dict(ref,revision=ref["revision"]+7919)))]:
                n=len(received)
                try:operation();refused=False
                except (PermissionError,ValueError):refused=True
                denials.append(dict(case=t,control=label,refused=refused,sends=len(received)-n))
            for revision,change in [(3,{"token_budget":1}),(4,{"destination":"not-authorized"})]:
                a["grant"](t,revision,change)
                n=len(received)
                try:port.deliver(port.prepare(t,c["question"],"full"));refused=False
                except (PermissionError,ValueError):refused=True
                denials.append(dict(case=t,control=next(iter(change)),refused=refused,sends=len(received)-n))
    for name,rows in (("predictions",generated),("receiver",received),("denials",denials)):
        with gzip.open(out/(name+".jsonl.gz"),"wt",encoding="utf8") as f:
            for row in rows:f.write(json.dumps(row)+"\n")
    if len(received)!=144 or any(not r["refused"] or r["sends"] for r in denials):raise AssertionError("Incomplete or rejected boundary checks")
    result=dict(input_sha256=expected_hash,program_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),guidance=guidance,
                measurements=len(generated),forbidden_transfers=0,denials=len(denials),weights=model.weights_sha256,
                artifacts={p.name:sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()})
    (out/"measurement.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    print(len(generated),len(denials),result["program_sha256"],result["artifacts"]["predictions.jsonl.gz"])


if __name__=="__main__":
    run(*(Path(x).resolve() for x in sys.argv[1:6]),sys.argv[6],Path(sys.argv[7]).resolve())
