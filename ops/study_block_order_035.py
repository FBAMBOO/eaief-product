"""Predeclare one whole-block swap on two existing public development sets, using the sealed 034 host."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_choice_operations_025 import freeze,trial

AREA=trial.BASE/"remediation-034/block-order-development"
ZIP=trial.BASE/"release-034/candidate/EAIEF-REF.zip"
SELF=Path(__file__).resolve()
SOURCES={"current":trial.BASE/"remediation-032/development/examples.json",
         "released":trial.BASE/"remediation-033/field-index-development/development.json"}
MEMBER="src/eaief/context/choices.py"


def read(p):return json.loads(p.read_bytes())
def wire(x):return json.dumps(x,separators=(",",":"),ensure_ascii=False,sort_keys=True).encode()


def swap(prompt):
    head,body=prompt.split("<|im_start|>user\n",1)
    if not body.startswith("Question:\n"):return prompt
    question,tail=body.split("\nAuthorized records:\n",1)
    records,options=tail.rsplit("\nOptions:\n",1)
    return head+"<|im_start|>user\nAuthorized records:\n"+records+"\n"+question+"\nOptions:\n"+options


def register():
    AREA.mkdir(parents=True,exist_ok=True)
    public=[]
    for dataset,path in SOURCES.items():
        for q in read(path):
            ident=sha256((dataset+"|"+q["id"]).encode()).hexdigest()[:24]
            doc=q["document" if dataset=="current" else "doc"]
            public.append(dict(id=ident,question=q["question"],options=q["options"],doc=doc))
    assert len(public)==90 and len({q["id"] for q in public})==90
    freeze(AREA/"public.json",public);reg=AREA/"registration.json"
    protocol=read(trial.BASE/"remediation-034/gate/registration.json")
    assert protocol["candidate"]==trial.pin(ZIP)
    with ZipFile(ZIP) as z:
        member_hashes={k:sha256(z.read(k)).hexdigest() for k in (MEMBER,"tests/context/native_model.py")}
    freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),driver=trial.pin(SELF),candidate=trial.pin(ZIP),
        public=trial.pin(AREA/"public.json"),sources={name:trial.pin(file) for name,file in SOURCES.items()},member_hashes=member_hashes,
        weight_sha256=protocol["sources"]["fixed"]["frozen_fields"]["model_sha256"],arms=["ordinary","swap","no_retrieval"],
        design="Use exactly the 36 public opposite-current-state and 54 public released/missing-field decisions; no original-gate or holdout questions. Swap only the complete Question and Authorized records blocks for the existing ordinary multiline 034 full input. Question, records including attributes and internal lines, trusted system text, choices, answer prefix and input authorization remain identical. A single-line no-retrieval input is byte-unchanged; run it once per key. One native 0.5B decision for each arm/key, two reserved output tokens/1024 total, seed 42, temperature 0, no retries of wrong or truncated decisions.",
        criteria="The combined 90-item score must strictly increase; neither 36-key nor 54-key set may decline. The number of opposite-state pairs with both answers correct may not decline on either set (12 and 18 pairs, each matched within domain and rotation). Report both-set individual strict gains and all 18 missing-field decisions separately. An eligible result is development only."))
    return reg


def worker(home,lane):
    reg=read(AREA/"registration.json")
    for pin in (reg["public"],reg["driver"],reg["candidate"]):assert trial.pin(trial.ROOT/pin["path"])==pin
    protected={Path(trial.ROOT/q["path"]).resolve() for q in reg["sources"].values()}
    def guard(event,args):
        if event=="open" and isinstance(args[0],str):
            p=Path(args[0]).resolve()
            if p in protected:raise PermissionError("The worker takes only the public answer-free view")
    sys.addaudithook(guard);sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from eaief.context.choices import fit_choice_prompt
    from native_model import LocalModel
    for k,expected in reg["member_hashes"].items():assert sha256((home/k).read_bytes()).hexdigest()==expected
    runtime=trial.TMP/"e3q11-llama";model=LocalModel(home/".runtime/verified",runtime,trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    assert model.weights_sha256==reg["weight_sha256"]
    folder=AREA/"native";folder.mkdir(exist_ok=True)
    with model.server(profile="choice-1024-2") as infer:
        for ix,q in enumerate(read(AREA/"public.json")):
            if ix%2!=lane:continue
            args=(q["question"],[wire(q["doc"]).decode()],q["options"])
            full,meta=fit_choice_prompt(*args,model.tokenize,1022);assert meta["layout"]=="full"
            no_doc=dict(q["doc"],text="No retrieved records.")
            baseline,_=fit_choice_prompt(q["question"],[wire(no_doc).decode()],q["options"],model.tokenize,1022)
            alternate=swap(full)
            assert alternate!=full and swap(baseline)==baseline
            for arm,prompt in (("ordinary",full),("swap",alternate),("no_retrieval",baseline)):
                f=folder/(q["id"]+"-"+arm+".json")
                if f.exists():continue
                tokens=model.tokenize(prompt);assert len(tokens)+2<=1024
                body=dict(prompt=tokens,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
                started=trial.stamp();response=infer(wire(body))
                assert response["prompt"]==prompt and response["content"].strip() in list("ABC")
                freeze(f,dict(id=q["id"],arm=arm,prompt=prompt,body=body,response=response,started=started,finished=trial.stamp()))


def run():
    reg=register();end=AREA/"end.json"
    if end.exists():return trial.pin(end)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    with TemporaryDirectory(prefix="eaief-order-035-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        def start(i):
            with (AREA/f"worker-{i}.log").open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,str(i)],cwd=home,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(start,(0,1)))
    files=sorted((AREA/"native").glob("*.json"));assert len(files)==270
    freeze(end,dict(registration=trial.pin(reg),finished=trial.stamp(),native=[trial.pin(x) for x in files]))
    return trial.pin(end)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),int(sys.argv[3]))
    else:print(run())
