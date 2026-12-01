"""Test an auditable field index on legacy source text before considering a product change."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial
from verify_system_budget_seal_029 import MODEL

AREA=trial.BASE/"remediation-033/field-index-development"
ZIP=trial.BASE/"release-033/candidate/EAIEF-REF.zip"


def fields(text):
    """Each entry identifies a scalar inside a complete JSON object on an original source line."""
    found=[]
    def walk(value,path):
        if isinstance(value,dict):
            for key,child in value.items():
                escaped=key.replace("~","~0").replace("/","~1")
                walk(child,path+"/"+escaped)
        elif isinstance(value,list):
            for i,child in enumerate(value):
                walk(child,path+"/"+str(i))
        else:
            found.append((line_number,path,value))
    for line_number,line in enumerate(text.splitlines(),1):
        first=line.find("{")
        if first==-1:
            continue
        try:
            value=json.loads(line[first:])
        except ValueError:
            continue
        if isinstance(value,dict):
            walk(value,"")
    return found


def examples():
    rows=[]
    for name,question,key,first,second in (
        ("exhibit","Which finish is specified by the released exhibition catalogue?","finish","matte","gloss"),
        ("route","Which walkway is finished in the released line?","terminus","Pier","Grove"),
        ("archive","Which storage medium does the released archival specification require?","medium","tape","disk"),
        ("sound","What channel mode does the released tape require?","mode","mono","stereo"),
        ("garden","What growing medium does the released greenhouse record specify?","medium","sand","soil"),
        ("parcel","Which package is selected in the released request?","seal","paper","foil")):
        for state,value in enumerate((first,second,None)):
            alternate=first if value!=first else second
            release={key:value} if value is not None else {"batch":"next"}
            # These unrelated facts deliberately reuse one candidate value.
            observed={"draft":{key:alternate},"released":release,"packing_example":{key:alternate}}
            material="Session history: preparatory records were consulted.\nCoverage: catalogue read completed.\nRegister "+json.dumps(observed,ensure_ascii=False)
            document=dict(kind="value",scope="catalogue/read",root="registry/"+name,known=1,unit="entry",valid_from=1,valid_until=40,text=material)
            choices=[first,second,"The released record does not specify the requested field."]
            for rotation in range(3):
                opts=choices[rotation:]+choices[:rotation]
                rows.append(dict(id=f"{name}-{state}-{rotation}",domain=name,state=state,question=question,
                    key=key,doc=document,options=opts,expected=choices[state]))
    return rows


def existing_sources():
    raw=trial.BASE/"remediation-030/gate"
    result={}
    for mode in ("fixed","free"):
        documents={}
        for file in sorted((raw/mode).glob("worker-*.sqlite")):
            with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                for task,body,h in db.execute("SELECT task,raw,sha256 FROM cells WHERE variant='D_full'"):
                    assert sha256(body).hexdigest()==h
                    text=json.loads(body)["evidence"][0]["text"]
                    assert documents.setdefault(task,text)==text
        assert len(documents)==24
        result[mode]={t:dict(chars=len(text),leaves=len(fields(text)),sha256=sha256(text.encode()).hexdigest()) for t,text in documents.items()}
    return result


def run():
    AREA.mkdir(parents=True,exist_ok=True)
    data=AREA/"development.json";freeze(data,examples())
    coverage=AREA/"source-coverage.json";freeze(coverage,existing_sources())
    assert any(e["leaves"] for mode in json.loads(coverage.read_bytes()).values() for e in mode.values())
    reg=AREA/"registration.json"
    freeze(reg,dict(registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else trial.stamp(),
        candidate=trial.pin(ZIP),dataset=trial.pin(data),source_coverage=trial.pin(coverage),program=trial.pin(Path(__file__).resolve()),
        proposal="One optional index of JSON pointer/scalar triples with exact source line numbers derived from complete legacy JSON objects. Keep the original strings, question, options, model and controls. Use ordinary rendering if no facts or if the index exceeds the original budget.",
        decision="Development only. Integrate only if the paired domain-cluster 95% lower confidence limit exceeds zero, both-state correct pairs increase, and missing-field mistakes do not increase. Six paired domains, three states and three option orders. Fixed sampling seed 9246 and 10000 draws."))
    with ZipFile(ZIP) as archive:
        render={};exec(compile(archive.read("src/eaief/context/choices.py"),"<sealed-renderer>","exec"),render)
    sys.path.insert(0,str(trial.ROOT/"tests/context"))
    from native_model import LocalModel
    engine=LocalModel(trial.ROOT/".runtime/verified",trial.TMP/"e3q11-llama",MODEL)
    raw=AREA/"native";raw.mkdir(exist_ok=True)
    observations=[]
    with engine.server() as infer:
        for q in json.loads(data.read_bytes()):
            doc=q["doc"]
            ordinary=render["choice_prompt"](q["question"],[json.dumps(doc,sort_keys=True,separators=(",",":"))],q["options"])
            index=fields(doc["text"])
            text=json.dumps(index,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c").replace(">","\\u003e")
            before,after=ordinary.rsplit("\nOptions:\n",1)
            proposal=before+"\nObserved fields [source line, JSON pointer, recorded value]: "+text+"\nOptions:\n"+after
            if not index or len(engine.tokenize(proposal))+2>1024:
                proposal=ordinary
            for arm,prompt in (("ordinary",ordinary),("index",proposal)):
                dest=raw/(q["id"]+"-"+arm+".json")
                if not dest.exists():
                    body=dict(prompt=engine.tokenize(prompt),n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
                    assert len(body["prompt"])+2<=1024
                    start=trial.stamp();response=infer(json.dumps(body,sort_keys=True,separators=(",",":")).encode())
                    freeze(dest,dict(id=q["id"],arm=arm,prompt=prompt,body=body,response=response,started=start,ended=trial.stamp()))
                obs=json.loads(dest.read_bytes());response=obs["response"];letter=response["content"].strip()
                assert obs["prompt"]==prompt and letter in ("A","B","C") and response["tokens_predicted"]<=2
                correct=not response["truncated"] and q["options"]["ABC".index(letter)]==q["expected"]
                observations.append((q["domain"],q["state"],int(q["id"][-1]),arm,correct,trial.pin(dest)))
    points={(domain,state,rot,arm):int(ok) for domain,state,rot,arm,ok,_ in observations}
    domains=sorted({r[0] for r in observations});arms=("ordinary","index")
    totals={a:sum(v for (*_,arm),v in points.items() if arm==a) for a in arms}
    missing={a:sum(points[d,2,r,a] for d in domains for r in range(3)) for a in arms}
    reversals={a:sum(all(points[d,s,r,a] for s in (0,1)) for d in domains for r in range(3)) for a in arms}
    differences=[sum(points[d,s,r,"index"]-points[d,s,r,"ordinary"] for s in range(3) for r in range(3))/9 for d in domains]
    rng=Random(9246)
    sample=sorted(sum(rng.choices(differences,k=6))/6 for _ in range(10000))
    eligible=sample[249]>0 and reversals["index"]>reversals["ordinary"] and missing["index"]>=missing["ordinary"]
    end=AREA/"result.json"
    freeze(end,dict(registration=trial.pin(reg),raw=[p for *_,p in observations],totals=totals,missing_correct=missing,
        decisive_reversals=reversals,domain_ci95=[sample[249],sample[9749]],eligible=eligible,model=engine.weights_sha256))
    print(trial.pin(end),totals,eligible)


if __name__=="__main__":
    run()
