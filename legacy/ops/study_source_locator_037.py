"""Evaluate a reversible, typed source locator separately from decision-selected diagnostic probes."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_block_order_035 import SOURCES, MEMBER, read, wire
from system_choice_operations_025 import freeze, trial
from verify_system_original_quality_025 import load

AREA = trial.BASE / "remediation-037/source-locator"
ZIP = trial.BASE / "release-035/candidate/EAIEF-REF.zip"
GATE = trial.BASE / "remediation-035/review/overall-gate.json"
SELF = Path(__file__).resolve()


def replacement(source):
    old = '''def _multiline_records(records, sectioned):'''
    new = '''def _source_attributes(record, locator):
    scope, root = record.get("scope"), record.get("root")
    if not locator or not isinstance(root, str) or not isinstance(scope, str):
        return "Source attributes: " + _quote(record)
    attributes = {key: value for key, value in record.items() if key not in ("root", "scope")}
    if scope and root.endswith(scope):
        location = "Source locator (root = prefix + scope): " + _quote({"prefix": root[:-len(scope)], "scope": scope})
    else:
        location = "Source locator: " + _quote({"root": root, "scope": scope})
    return "Source attributes: " + _quote(attributes) + "\\n" + location


def _multiline_records(records, sectioned, locator):'''
    updates = [(old, new),
        ('safe += "\\nSource attributes: " + _quote(record)', 'safe += "\\n" + _source_attributes(record, locator)'),
        ('expand=True, sectioned=False):','expand=True, sectioned=False, locator=False):'),
        ('_multiline_records(records, sectioned)\n','_multiline_records(records, sectioned, locator)\n'),
        ('    if full_count <= available:\n        return full, info',
         '''    if full_count <= available:
        located = choice_prompt(question, records, options, locator=True)
        if located != full:
            located_count = len(tokenize(located))
            if located_count <= available:
                return located, dict(info, layout="source_locator", locator_tokens=located_count)
        return full, info''')]
    for a, b in updates:
        assert source.count(a) == 1, a
        source=source.replace(a,b)
    return source


def locator_samples():
    rows=[]
    for domain, other in (("cedar","maple"),("blue","ochre"),("drum","reed"),("north","east")):
        for shape in ("shared","independent"):
            for ask in ("scope","root"):
                scope = "district/"+domain
                root = "archive/"+scope if shape=="shared" else "shelf/"+other
                question = "Which exact "+ask+" locator identifies the supplied register? Give its complete value."
                doc = dict(kind="value",known=1,root=root,scope=scope,unit="register",valid_from=1,valid_until=40,
                    text='Session history: loaded a catalogue entry.\nInspection log {"format":"paper","routing_update":false}')
                answer = doc[ask]
                distractors = [doc["scope" if ask=="root" else "root"], "pending/"+other]
                for rotation in range(3):
                    opts=[answer,*distractors]
                    opts=opts[rotation:]+opts[:rotation]
                    yield dict(id=f"{domain}-{shape}-{ask}-{rotation}",doc=doc,question=question,options=opts,
                               domain=domain,shape=shape,ask=ask,rotation=rotation)


def register():
    AREA.mkdir(parents=True,exist_ok=True)
    with ZipFile(ZIP) as z:
        source=z.read(MEMBER);proposal=replacement(source.decode()).encode()
        members={k:sha256(z.read(k)).hexdigest() for k in (MEMBER,"src/eaief/context/framed_choice.py","tests/context/native_model.py")}
    staged=AREA/"candidate-choices.py"
    if not staged.exists():staged.write_bytes(proposal)
    assert staged.read_bytes()==proposal
    public=[]
    for group,path in SOURCES.items():
        for q in read(path):
            public.append(dict(id=q["id"],group=group,question=q["question"],options=q["options"],doc=q.get("document", q.get("doc"))))
    public.extend(dict(row,group="locator") for row in locator_samples())
    assert len(public)==138
    freeze(AREA/"public.json",public)
    paired=[]; grade=read(GATE)
    for mode,panel in grade["regimes"].items():
        raw=load(panel["evidence"])
        truth={(r["task"],r["arm"],r["seed"]):r for r in panel["keys"]}
        for (task,arm,seed),r in sorted(truth.items()):
            if arm!="D_full":continue
            key=(task,"baseline",seed);control=truth[key]
            if r["correct"]==control["correct"]:continue
            full,base=raw[task,arm,seed],raw[key]
            assert (full[0],base[0])==(r["raw"],control["raw"])
            paired.append(dict(id=f"{mode}-{task}-{seed}",mode=mode,task=task,seed=seed,
                full_prompt=full[1]["prompt"],base_prompt=base[1]["prompt"],full_raw=full[0],base_raw=base[0]))
    assert len(paired)==26
    freeze(AREA/"diagnostic-public.json",paired)
    reg=AREA/"registration.json"
    freeze(reg,dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),program=trial.pin(SELF),
        candidate=trial.pin(ZIP),proposal=trial.pin(staged),members=members,weight=grade["model_sha256"],
        full_gate=trial.pin(GATE),public=trial.pin(AREA/"public.json"),diagnostic=trial.pin(AREA/"diagnostic-public.json"),
        development_sources={k:trial.pin(p) for k,p in SOURCES.items()},
        diagnostic_method="All 26 discordant original pairs. Reproduce both actual anchors. At constant full business rows and full envelope separately substitute a neutral JSON root, scope, and both. These lexical interventions can also change token count. They never determine source choice, grade or product admission.",
        method="One released 035 full-input representation and one prospective representation. For ordinarily admitted multiline evidence, isolate string scope and root into a reversible typed locator. Coalesce a repeated suffix if and only if the exact root ends with its nonempty scope. Match previous fallback and budget when either representation exceeds the available authorization. No semantic lookup, task/seed/option routing, or model output processing.",
        criteria="90 public business development keys from two fixed sets (36 current, 54 released). Combined score must increase, neither set, neither of the two 18-pair counterfactual both-correct counts, nor 18 missing-field cases may decline. On 48 fresh development identity probes, neither total correct nor any of four 12-key shape/field groups may decline. Require exact source/option reconstruction, no new inadmissibility and byte-identical no-retrieval input. Do not choose among alternatives on original or holdout outcomes.",
        conditions=dict(dev=["ordinary","locator","baseline"],diagnosis=["baseline","full","neutral_root","neutral_scope","neutral_both"]),
        max_concurrent_models=3,auth=dict(total=1024,output=2,external_usd=0),temperature=0))
    return reg


def controls(prompt):
    head,rest=prompt.rsplit("\nSource attributes: ",1)
    attrs,tail=rest.split("\nOptions:\n",1);doc=json.loads(attrs)
    for name,fields in (("neutral_root",dict(root="registry/item")),("neutral_scope",dict(scope="item")),("neutral_both",dict(root="registry/item",scope="item"))):
        neutral=json.dumps(dict(doc,**fields),ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e")
        yield name,head+"\nSource attributes: "+neutral+"\nOptions:\n"+tail


def worker(home,lane):
    reg=read(AREA/"registration.json")
    for key in ("program","public","candidate","proposal","diagnostic"):
        assert trial.pin(trial.ROOT/reg[key]["path"])==reg[key]
    protected={str((trial.ROOT[p["path"]]).resolve()).casefold() for p in (*reg["development_sources"].values(),reg["full_gate"])}
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and str(Path(args[0]).resolve()).casefold() in protected:
            raise PermissionError("Native worker uses answer-free inputs")
    sys.addaudithook(guard)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    from eaief.context.choices import fit_choice_prompt
    from native_model import LocalModel
    proposal={"__name__":"eaief.context.proposed_locator","__package__":"eaief.context"}
    exec(compile((AREA/"candidate-choices.py").read_bytes(),"<sealed-locator>","exec"),proposal)
    for k,v in reg["members"].items():assert sha256((home/k).read_bytes()).hexdigest()==v
    model=LocalModel(home/".runtime/verified",trial.TMP/"e3q11-llama",trial.TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    assert model.weights_sha256==reg["weight"]
    folder=AREA/("diagnostic-native" if lane==2 else "development-native");folder.mkdir(exist_ok=True)
    with model.server(profile="choice-1024-2") as infer:
        cases=read(AREA/("diagnostic-public.json" if lane==2 else "public.json"))
        for ix,q in enumerate(cases):
            if lane<2 and ix%2!=lane:continue
            if lane==2:
                ident=q["id"];seed=q["seed"]
                branches=[("baseline",q["base_prompt"]),("full",q["full_prompt"]),*controls(q["full_prompt"])]
            else:
                ident=q["group"]+"-"+q["id"];seed=42
                args=q["question"],[wire(q["doc"]).decode()],q["options"]
                full,meta=fit_choice_prompt(*args,model.tokenize,1022)
                located,new=proposal["fit_choice_prompt"](*args,model.tokenize,1022)
                empty=dict(q["doc"],text="No retrieved records.")
                bargs=q["question"],[wire(empty).decode()],q["options"]
                baseline=fit_choice_prompt(*bargs,model.tokenize,1022)[0]
                assert proposal["fit_choice_prompt"](*bargs,model.tokenize,1022)[0]==baseline
                assert meta["layout"]=="full" and new["layout"]=="source_locator"
                branches=[("ordinary",full),("locator",located),("baseline",baseline)]
            for arm,prompt in branches:
                filename=sha256(wire([ident,arm])).hexdigest()+".json";out=folder/filename
                if out.exists():continue
                tokens=model.tokenize(prompt);assert len(tokens)+2<=1024
                body=dict(prompt=tokens,seed=seed,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
                start=trial.stamp();response=infer(wire(body))
                assert response["prompt"]==prompt and response["tokens_evaluated"]==len(tokens)
                freeze(out,dict(id=ident,arm=arm,prompt=prompt,body=body,wire_sha256=sha256(wire(body)).hexdigest(),
                    response=response,started=start,finished=trial.stamp()))


def run():
    reg=register();end=AREA/"end.json"
    if end.exists():return trial.pin(end)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    with TemporaryDirectory(prefix="eaief-loc037-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        def start(lane):
            with (AREA/f"worker-{lane}.log").open("ab") as log:
                subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,str(lane)],cwd=home,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(start,range(3)))
    refs={name:[trial.pin(p) for p in sorted((AREA/name).glob("*.json"))] for name in ("diagnostic-native","development-native")}
    assert [len(refs[k]) for k in refs]==[130,414]
    freeze(end,dict(registration=trial.pin(reg),sealed_at=trial.stamp(),raw=refs))
    return trial.pin(end)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),int(sys.argv[3]))
    else:print(run())
