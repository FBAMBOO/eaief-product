"""Register and exercise a single 7B candidate with the stable 035 normal choice entry."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from study_block_order_035 import MEMBER,read,wire
from system_capability_gate_037 import AREA as CAP, DESCRIPTOR, WEIGHT, ZIP, bind_host, trial
from verify_system_reuse import checked,ref
from verify_system_root_causes_025 import immutable

AREA=trial.BASE/"remediation-039/evidence-scope"
SELF=Path(__file__).resolve()


def register():
    import prepare_evidence_scope_039 as author
    proposal=author.proposal();author.material()
    descriptor=read(DESCRIPTOR)
    assert descriptor["candidate"]==ref(ZIP) and descriptor["parallel_receivers"]==1
    assert descriptor["input_plus_output_tokens"]==1024 and descriptor["output_tokens"]==2
    with ZipFile(ZIP) as z: pins={n:sha256(z.read(n)).hexdigest() for n in (MEMBER,"src/eaief/context/framed_choice.py","tests/context/native_model.py")}
    path=AREA/"registration.json";report=read(path) if path.exists() else {}
    subject=immutable(AREA/"subject.json",dict(parent_package=ref(ZIP),parent_member=pins[MEMBER],
        candidate_member=ref(proposal),parent_weight_registration=ref(DESCRIPTOR),weights=descriptor["assets"]["weights"],
        native_host=pins["tests/context/native_model.py"],cpu_threads=8,batch_threads=8,parallel_receivers=1,scope="Isolated 039 research rendering on the registered 7B weight."))
    return immutable(path,dict(registered_at=report.get("registered_at",trial.stamp()),subject=subject,program=ref(SELF),
         material_generator=ref(Path(author.__file__).resolve()),inputs=ref(AREA/"public.json"),rubric=ref(AREA/"rubric.json"),
         prior_identities=ref(author.IDENTITIES),native_adapter=ref(Path(bind_host.__code__.co_filename).resolve()),members=pins,
         seed=42,input_plus_output=1024,output=2,temperature=0,external_usd=0,items=48,logical_decisions=144,
         method="Two independent material-inspection domains, six states, all three option positions. Twelve previously frozen source-identity items, first lexical domain, both locator shapes and both fields. Execute ordinary and scoped variants once per item. An identical baseline request may reuse only the same exact received bytes, seed and 7B descriptor. Original task scores, original questions and held-out material are unavailable to inference.",
         criteria=["Strict increase in total business correctness and no decline in any of the six states, including contrary policy and unrelated records.",
         "Preserve every source-identity subgroup (shared and independent root and scope) and the number of correctly resolved pairs consisting of a linked record and its opposite.",
         "For every served request verify authorized question, raw sources, metadata, option order, actual native tokens and frozen 1024/2 limits. Preserve the old request whenever only that request fits. Reject an unqualified variant without searching alternate wording."],
         receiver_condition="The 035/7B blind and attribution must have released their sole inference slot. The predecessor attribution/end.json is written after process exit. No other 7B job runs during this study."))


def worker(home):
    reg=read(AREA/"registration.json");s=read(checked(reg["subject"]))
    checked(reg["inputs"]);checked(s["candidate_member"]);checked(s["parent_package"]);checked(reg["native_adapter"])
    protected={(trial.ROOT/reg[k]["path"]).resolve() for k in ("rubric","material_generator")}
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and Path(args[0]).resolve() in protected:
            raise PermissionError("Only answer-free data reach the worker")
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from eaief.context.choices import fit_choice_prompt
    for n,d in reg["members"].items():assert sha256((home/n).read_bytes()).hexdigest()==d
    ns={"__name__":"eaief.context.scoped_study", "__package__":"eaief.context"}
    exec(compile(checked(s["candidate_member"]).read_bytes(),"<sealed-scope>","exec"),ns)
    root=AREA/"native";root.mkdir(exist_ok=True);resources=AREA/"resources";resources.mkdir(exist_ok=True)
    model=bind_host(home,resources)(home/".runtime/verified",trial.TMP/"e3q11-llama",WEIGHT)
    assert model.weights_sha256==s["weights"]
    links=[]
    with model.server(profile="choice-1024-2") as infer:
        for item in read(checked(reg["inputs"])):
            def raw(doc):return item["question"],[wire(doc).decode()],item["options"],model.tokenize,1022
            args=raw(item["doc"]);ordinary,old=fit_choice_prompt(*args);scoped,new=ns["fit_choice_prompt"](*args)
            assert old["layout"]=="full" and new["layout"]=="evidence_scope" and scoped!=ordinary
            tight=(*args[:-1],len(model.tokenize(ordinary)))
            assert ns["fit_choice_prompt"](*tight)==fit_choice_prompt(*tight)
            args=raw(dict(item["doc"],text="No retrieved records."));baseline=fit_choice_prompt(*args)[0]
            assert ns["fit_choice_prompt"](*args)[0]==baseline
            for arm,prompt in (("ordinary",ordinary),("scoped",scoped),("baseline",baseline)):
                tokens=model.tokenize(prompt);assert len(tokens)+2<=1024
                body=dict(prompt=tokens,seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
                packet=wire(body);digest=sha256(packet).hexdigest()
                name=(arm+"-"+digest if arm=="baseline" else item["id"]+"-"+arm)+".json"
                path=root/name
                if not path.exists():
                    started=trial.stamp();result=infer(packet)
                    assert result["prompt"]==prompt and result["tokens_evaluated"]==len(tokens) and not result["truncated"]
                    immutable(path,dict(arm=arm,prompt=prompt,body=body,sha256=digest,started=started,finished=trial.stamp(),response=result))
                prev=read(path);assert prev["body"]==body and prev["prompt"]==prompt and prev["sha256"]==digest
                links.append(dict(id=item["id"],arm=arm,raw=ref(path)))
    immutable(AREA/"links.json",links)


def run():
    prereg=register();attribution=ref(CAP/"attribution/end.json")
    pred=read(checked(attribution));assert pred.get("finished") and pred["raw"]
    entry=AREA/"start.json";old=read(entry) if entry.exists() else {}
    immutable(entry,dict(registration=prereg,predecessor_end=attribution,started=old.get("started",trial.stamp())))
    end=AREA/"end.json"
    if end.exists():return ref(end)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief039-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        with (AREA/"worker.log").open("ab") as log:
            subprocess.run([sys.executable,"-I","-B","-X","utf8",SELF,"worker",home],cwd=home,stdout=log,stderr=log,check=True)
    links=read(AREA/"links.json");assert len(links)==144
    files=[ref(p) for p in sorted((AREA/"native").glob("*.json"))]
    assert len(files)==len({r["raw"]["sha256"] for r in links})
    return immutable(end,dict(registration=prereg,start=ref(entry),links=ref(AREA/"links.json"),native=files,
                             resources=[ref(p) for p in sorted((AREA/"resources").glob("resources-*.json"))],finished=trial.stamp()))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]))
    elif sys.argv[1:]==["register"]:print(register())
    else:print(run())
