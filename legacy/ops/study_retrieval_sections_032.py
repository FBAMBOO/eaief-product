"""Test a fixed evidence presentation on new, public development examples before a release gate."""
from collections import Counter
from pathlib import Path
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial
from verify_system_budget_seal_029 import MODEL

AREA=trial.BASE/"remediation-032/development"
PARENT=trial.BASE/"release-031/candidate/EAIEF-REF.zip"
MEMBER="src/eaief/context/choices.py"


def sectioned(prompt):
    head,tail=prompt.split("<|im_start|>user\nQuestion:\n",1)
    question,material=tail.split("\nAuthorized records:\nSource text:\n",1)
    body,rest=material.split("\nSource attributes: ",1)
    attributes,offers=rest.split("\nOptions:\n",1)
    lines=body.split("\n")
    n=0
    while n<len(lines) and lines[n].startswith(("| Session history:", "| Coverage:")):
        n+=1
    parts=["Authorized records:", "Source attributes: "+attributes]
    if n:
        parts+=["Retrieval notes:",*lines[:n]]
    parts+=["Source observations:",*lines[n:],"Question:",question,"Options:",offers]
    return head+"<|im_start|>user\n"+"\n".join(parts)


def examples():
    cases=[
        ("exhibit","Which room is assigned to the next exhibit?", "Room register", "assigned", ("Marble","Pine","Cedar"), ("Marble","Pine")),
        ("books","Which depot is authorized for the book transfer?", "Transfer record","destination", ("Forest","Lake","Hill"), ("Lake","Hill")),
        ("device","What is the current status of the instrument reservation?", "Instrument calendar","reservation", ("confirmed","cancelled","pending"), ("confirmed","pending")),
        ("sample","Which treatment is recorded for this sample?", "Treatment register","treatment", ("cool","warm","dry"), ("dry","cool")),
        ("printing","Which paper format is approved for the current print run?", "Press register","paper", ("ledger","letter","folio"), ("letter","folio")),
        ("locker","What is the current storage zone for the shipment?", "Stock register","zone", ("Amber","Copper","Jade"), ("Copper","Jade"))]
    items=[]
    for index,(name,question,label,field,choices,states) in enumerate(cases):
        for trial_index,active in enumerate(states):
            other=states[1-trial_index]
            text="\n".join(["Session history: previous work sheet used "+other+".",
                "Coverage: all requested registers returned rows. A completed lookup applies to the register read.",
                "Prior observation "+json.dumps({field:other,"current":False},sort_keys=True),
                label+" "+json.dumps({field:active,"current":True},sort_keys=True)])
            for shift in range(3):
                options=list(choices[shift:]+choices[:shift])
                key="dev-"+name+"-"+str(trial_index)+"-"+str(shift)
                doc=dict(kind="value",scope="development/observations",root="register/"+name,known=1,unit="record",valid_from=1,valid_until=40,text=text)
                items.append(dict(id=key,question=question,options=options,document=doc,gold="ABC"[options.index(active)]))
    return items


def run():
    AREA.mkdir(parents=True,exist_ok=True)
    reg=AREA/"registration.json"
    dataset=AREA/"examples.json"
    freeze(dataset,examples())
    freeze(reg,dict(registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else trial.stamp(),
        program=trial.pin(Path(__file__).resolve()),candidate=trial.pin(PARENT),dataset=trial.pin(dataset),
        scope="Synthetic development comparison, independent of the archived benchmark and fresh holdout. Six domains, opposite recorded states, three cyclic option orders each, 36 matched pairs.",
        claim="For labeled retrieval/session notes followed by business observations, show retrieval notes separately, source attributes first and the task immediately before choices. Preserve every source line and option. Evaluate one proposed renderer against 031.",
        decision="Use the proposed layout in a subsequent qualification attempt only if more of the 36 declared development decisions agree with the current record. Otherwise restrict the next version to budget compatibility."))
    with ZipFile(PARENT) as z:
        scope={}
        exec(compile(z.read(MEMBER),MEMBER,'exec'),scope)
    sys.path.insert(0,str(trial.ROOT/"tests/context"))
    from native_model import LocalModel
    engine=LocalModel(trial.ROOT/".runtime/verified",trial.TMP/"e3q11-llama",MODEL)
    data=json.loads(dataset.read_bytes());raw=AREA/"native";raw.mkdir(exist_ok=True)
    with engine.server() as infer:
        for q in data:
            base=scope["choice_prompt"](q["question"],[json.dumps(q["document"],sort_keys=True,separators=(",",":"))],q["options"])
            for template,prompt in (("031",base),("proposed",sectioned(base))):
                file=raw/(q["id"]+"-"+template+".json")
                if file.exists():continue
                body=dict(prompt=engine.tokenize(prompt),n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
                assert len(body["prompt"])+2<=1024
                start=trial.stamp()
                response=infer(json.dumps(body,sort_keys=True,separators=(",",":")).encode())
                assert response["content"].strip() in ("A","B","C") and 0<response["tokens_predicted"]<=2
                freeze(file,dict(id=q["id"],template=template,prompt=prompt,body=body,response=response,started=start,ended=trial.stamp()))
    total=Counter(); transitions=Counter()
    for q in data:
        values=[]
        for t in ("031","proposed"):
            row=json.loads((raw/(q["id"]+"-"+t+".json")).read_bytes())
            assert row["body"]["prompt"]==engine.tokenize(row["prompt"])
            ok=row["response"]["content"].strip()==q["gold"]
            total[t]+=int(ok);values.append(ok)
        transitions[str(tuple(values))]+=1
    result=AREA/"result.json"
    freeze(result,dict(registration=trial.pin(reg),model_sha256=engine.weights_sha256,totals=dict(total),
        transitions=dict(transitions),decisions=36,observations=[trial.pin(p) for p in sorted(raw.glob("*.json"))],
        eligible=total["proposed"]>total["031"]))
    print(trial.pin(result),dict(total))


if __name__=="__main__":run()
