"""Compare a single source-line fact projection with unmodified release 032 on new synthetic records."""
from collections import defaultdict
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial
from verify_system_budget_seal_029 import MODEL

AREA=trial.BASE/"remediation-032/typed-projection-study"
ZIP=trial.BASE/"release-032/candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()
MEMBER="src/eaief/context/choices.py"
HEADER="Typed fact rows:"
UNKNOWN="Not established by the current records"


def wire(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"))


def read(path):return json.loads(path.read_bytes())


def unambiguous(pairs):
    fields=dict(pairs)
    if len(fields)!=len(pairs):raise ValueError("Duplicate field in source object")
    return fields


def project(document):
    """Only complete, explicitly typed record sets support a derived observation."""
    lines=document["text"].split("\n")
    if not lines or lines[0]!=HEADER or len(lines)<2:return None
    evidence=defaultdict(list)
    source=[];current=[]
    for index,line in enumerate(lines[1:],2):
        try:row=json.loads(line,object_pairs_hook=unambiguous)
        except ValueError:return None
        if not isinstance(row,dict) or set(row)!={"scope","current","facts"}:return None
        if not isinstance(row["scope"],str) or type(row["current"]) is not bool or not isinstance(row["facts"],dict):return None
        if not all(isinstance(k,str) and k and type(v) in (str,int,bool) for k,v in row["facts"].items()):return None
        source.append(dict(line=index,sha256=sha256(line.encode()).hexdigest()))
        if row["scope"]!=document["scope"] or not row["current"]:continue
        current.append(index)
        for key,value in row["facts"].items():evidence[key].append((index,value))
    facts={}
    for key,entries in sorted(evidence.items()):
        values={wire(value) for _,value in entries}
        facts[key]=dict(lines=[n for n,_ in entries],consistent=len(values)==1)
        if len(values)==1:facts[key]["value"]=entries[0][1]
    return dict(document_sha256=sha256(document["text"].encode()).hexdigest(),scope=document["scope"],
                recognized=source,current=current,facts=facts)


def display(projection):
    safe=lambda value:wire(value).replace("<","\\u003c").replace(">","\\u003e")
    lines=["Current facts from matching record rows:"]
    if not projection["current"]:lines.append("No current row matches the record scope.")
    for key,fact in projection["facts"].items():
        value=safe(fact["value"]) if fact["consistent"] else "unresolved: conflicting current values"
        lines.append(safe(key)+" = "+value+" (source lines "+", ".join(map(str,fact["lines"]))+")")
    lines.append("A field absent from these current rows is not established.")
    return "\n".join(lines)


def render(build,entry,arm,tokenize,available):
    document=entry["document"];args=(entry["question"],[wire(document)],entry["options"])
    base,_=build["fit_choice_prompt"](*args,tokenize,available)
    if arm=="032":return base,None,"original"
    trace=project(document)
    if trace is None:return base,None,"untyped"
    records,decision=base.split("\nQuestion:\n",1)
    proposed=records+"\n"+display(trace)+"\nQuestion:\n"+decision
    if len(tokenize(proposed))>available:return base,trace,"budget_fallback"
    return proposed,trace,"projected"


def fixtures():
    domains=[("kiln","finish","satin","gloss"),("broadcast","channel","copper","slate"),
             ("seedbank","cabinet","willow","spruce"),("film","format","square","wide")]
    examples=[];truth={}
    for d,(domain,field,left,right) in enumerate(domains):
        scope=domain+"/site-"+str(211+d)
        def row(sc,on,fields):return wire(dict(scope=sc,current=on,facts=fields))
        for state in ("left","right","no_matching","unrelated","conflict"):
            rows=[row(scope,False,{field:right}),row(domain+"/other",True,{field:left})]
            if state in ("left","right","conflict"):
                rows.append(row(scope,True,{field:right if state=="right" else left}))
            if state=="conflict":rows.append(row(scope,True,{field:right}))
            if state!="no_matching":rows.append(row(scope,True,{"count":17+d}))
            if d%2:rows.reverse()
            target=left if state=="left" else right if state=="right" else UNKNOWN
            options=[left,right,UNKNOWN]
            for shift in range(3):
                choices=options[shift:]+options[:shift]
                ident=sha256((domain+state+str(shift)).encode()).hexdigest()[:16]
                document=dict(kind="value",known=1,root="isolated/register",scope=scope,unit="record",
                              valid_from=1,valid_until=40,text="\n".join([HEADER,*rows]))
                examples.append(dict(id=ident,document=document,question="What "+field+" is currently established for "+scope+"?",options=choices))
                truth[ident]=dict(domain=domain,state=state,shift=shift,answer="ABC"[choices.index(target)])
    return examples,truth


def register():
    AREA.mkdir(parents=True,exist_ok=True)
    public,gold=fixtures()
    freeze(AREA/"public.json",public);freeze(AREA/"development-key.json",gold)
    reg=AREA/"registration.json"
    with MODEL.open("rb") as model:
        weight_sha=file_digest(model,"sha256").hexdigest()
    freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),program=trial.pin(SELF),archive=trial.pin(ZIP),
        public=trial.pin(AREA/"public.json"),development_key=trial.pin(AREA/"development-key.json"),pairs=60,model=dict(sha256=weight_sha),
        design="Four previously unused domains; two opposite records, no matching current row, unrelated current fields, conflicting current rows. Three cyclic option orders per state. Fixed 032 consumer and one source-only mechanism; all original text retained. 1024 total tokens, two reserved. An additional deterministic boundary uses the exact original token count to force optional-projection fallback.",
        decision="At least three additional correct decisions among 60, at least one additional double-correct opposite-state pair among 12, and no increase in false assertions among 36 missing, unrelated or conflicting decisions. Report every state's errors and all three thresholds; a pass is developmental only."))
    return reg


def observe():
    reg=read(AREA/"registration.json")
    assert reg["program"]==trial.pin(SELF) and reg["archive"]==trial.pin(ZIP)
    def guard(event,args):
        if event=="open" and isinstance(args[0],str):
            name=Path(args[0]).name
            if name=="development-key.json":raise PermissionError("Development worker receives public inputs only")
    sys.addaudithook(guard)
    sys.path.insert(0,str(trial.ROOT/"tests/context"))
    from native_model import LocalModel
    engine=LocalModel(trial.ROOT/".runtime/verified",trial.TMP/"e3q11-llama",MODEL)
    assert engine.weights_sha256==reg["model"]["sha256"]
    with ZipFile(ZIP) as archive:
        build={};exec(compile(archive.read(MEMBER),MEMBER,"exec"),build)
    folder=AREA/"native";folder.mkdir(exist_ok=True)
    public=read(trial.ROOT/reg["public"]["path"])
    with engine.server() as infer:
        for e in public:
            for arm in ("032","projection"):
                out=folder/(e["id"]+"-"+arm+".json")
                if out.exists():continue
                prompt,trace,mode=render(build,e,arm,engine.tokenize,1022);tokens=engine.tokenize(prompt)
                assert len(tokens)<=1022
                body=dict(prompt=tokens,n_predict=2,cache_prompt=False,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"])
                start=trial.stamp();response=infer(wire(body).encode())
                assert response["content"].strip() in ("A","B","C") and not response["truncated"]
                freeze(out,dict(id=e["id"],arm=arm,mode=mode,prompt=prompt,trace=trace,body=body,response=response,started=start,ended=trial.stamp()))
    example=public[0]
    original,_,_=render(build,example,"032",engine.tokenize,1022)
    ceiling=len(engine.tokenize(original))
    answer,trace,mode=render(build,example,"projection",engine.tokenize,ceiling)
    assert original==answer and mode=="budget_fallback" and trace
    freeze(AREA/"budget-fallback.json",dict(public_id=example["id"],native_available=ceiling,original=original,actual=answer,mode=mode))
    files=sorted(folder.glob("*.json"));assert len(files)==120
    freeze(AREA/"native-seal.json",dict(registration=trial.pin(AREA/"registration.json"),finished=trial.stamp(),
        native=[trial.pin(path) for path in files],budget_fallback=trial.pin(AREA/"budget-fallback.json")))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:observe()
    else:
        import subprocess
        register()
        if not (AREA/"native-seal.json").exists():
            subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker"],check=True)
        print(trial.pin(AREA/"native-seal.json"))
