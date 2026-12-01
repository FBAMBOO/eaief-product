"""Render from both exact frozen distributions and compare their native 7B decisions serially."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_capability_gate_037 as cap
from study_block_order_035 import wire,MEMBER
from verify_system_reuse import read,ref,checked
from verify_system_root_causes_025 import immutable

AREA=cap.trial.BASE/"remediation-040/order-capability"
DEV=AREA/"development"
OLD=cap.DESCRIPTOR
SELF=Path(__file__).resolve()
ARCHIVES={v:cap.trial.BASE/f"release-{v}/candidate/EAIEF-REF.zip" for v in ("035","036")}
ASSET=AREA/"trial-weight-registration.json"


def register():
    import prepare_order_capability_040 as author
    author.create()
    selection=cap.trial.BASE/"remediation-040/layout/development-selection.json";choice=read(selection)
    assert choice["selected"]=="data_rows_first_extended"
    old=read(OLD);assert old["candidate"]==ref(ARCHIVES["035"])
    members={}
    for version,path in ARCHIVES.items():
        with ZipFile(path) as z:
            members[version]={n:sha256(z.read(n)).hexdigest() for n in (MEMBER,"src/eaief/context/framed_choice.py",cap.HOST)}
    assert members["035"][MEMBER]!=members["036"][MEMBER]
    assert all(members["035"][n]==members["036"][n] for n in (cap.HOST,"src/eaief/context/framed_choice.py"))
    subject=immutable(ASSET,dict(old,candidate=ref(ARCHIVES["036"]),previous_descriptor=ref(OLD),product_member=members["036"][MEMBER],
          selection=ref(selection),scope="Unmodified 036 archive with separately registered 7B 8-thread, single-slot receiver."))
    p=AREA/"registration.json";oldreg=read(p) if p.exists() else {}
    return immutable(p,dict(registered_at=oldreg.get("registered_at",cap.trial.stamp()),program=ref(SELF),author=ref(Path(author.__file__).resolve()),
        scorer=ref(SELF.with_name("verify_order_development_040.py")),candidate=ref(ARCHIVES["036"]),parent=ref(ARCHIVES["035"]),subject=subject,
        baseline_weight=ref(OLD),members=members,selection=ref(selection),catalogue=ref(AREA/"bulletin-register.sqlite"),
        public=ref(AREA/"public.json"),rubric=ref(AREA/"rubric.json"),items=72,logical=216,input_plus_output=1024,output=2,seed=42,
        method="New independent pair of reference domains, reciprocal live readings, a missing field or actual committed withdrawal, both documentary orders and three complete answer rotations. Preserve source identity with root/scope questions that use the same real source text. Each product renders in a separate process loaded from its own archive. A single serial 7B instance executes every product full request. Only same-packet, same-seed, same-weight no-retrieval controls may be reused.",
        criteria=["Strict improvement in total decision score on 48 items. No decline in either source ordering or in each of issued-first, issued-second, missing information, withdrawn.",
                  "For the same domain/order/rotation, count pairs correct across the two opposing active values, and across the first active versus missing or withdrawn. No pair count may decline.",
                  "No decline in root/scope source-identity score for either input order. All supplied bytes, actual source events, option rotations, no-retrieval inputs and 1024/2 limits must verify."]))


def isolate():
    protected={ (AREA/n).resolve() for n in ("rubric.json","bulletin-register.sqlite") }
    protected.add(SELF.with_name("prepare_order_capability_040.py").resolve())
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and Path(args[0]).resolve() in protected:
            raise PermissionError("Only answer-free packets are exposed to this worker")
    sys.addaudithook(guard)


def model(home,version,resources=None):
    cap.DESCRIPTOR=OLD if version=="035" else ASSET
    return cap.bind_host(home,resources)(home/".runtime/verified",cap.trial.TMP/"e3q11-llama",cap.WEIGHT)


def render(home,version):
    isolate();reg=read(AREA/"registration.json");pkg=ARCHIVES[version]
    assert ref(pkg)==reg["parent" if version=="035" else "candidate"]
    sys.path.insert(0,str(home/"src"))
    import eaief.context.choices as ordinary
    assert Path(ordinary.__file__).resolve()==home/MEMBER
    for n,d in reg["members"][version].items():assert sha256((home/n).read_bytes()).hexdigest()==d
    engine=model(home,version);packets=[]
    for q in read(checked(reg["public"])):
        material={}
        for arm,doc in (("full",q["doc"]),("baseline",dict(q["doc"],text="No retrieved records."))):
            prompt,info=ordinary.fit_choice_prompt(q["question"],[wire(doc).decode()],q["options"],engine.tokenize,1022)
            ids=engine.tokenize(prompt);assert info["layout"]=="full" and len(ids)+2<=1024
            material[arm]=dict(prompt=prompt,ids=ids)
        packets.append(dict(id=q["id"],**material))
    immutable(DEV/f"render-{version}.json",dict(archive=ref(pkg),renderer=reg["members"][version][MEMBER],id_count=len(packets),packets=packets))


def native(home):
    isolate();reg=read(AREA/"registration.json");materials={}
    for version in ARCHIVES:
        frozen=read(DEV/f"render-{version}.json")
        assert frozen["archive"]==ref(ARCHIVES[version]) and frozen["renderer"]==reg["members"][version][MEMBER]
        materials[version]={q["id"]:q for q in frozen["packets"]}
    root=DEV/"native";root.mkdir(exist_ok=True);resources=DEV/"resources";resources.mkdir(exist_ok=True)
    engine=model(home,"036",resources)
    records=[]
    with engine.server(profile="choice-1024-2") as infer:
        for q in read(checked(reg["public"])):
            i=q["id"];old,new=(materials[v][i] for v in ARCHIVES)
            assert old["baseline"]==new["baseline"] and old["full"]!=new["full"]
            for arm,entry in (("035",old["full"]),("036",new["full"]),("baseline",old["baseline"])):
                body=dict(prompt=entry["ids"],seed=42,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
                b=wire(body);h=sha256(b).hexdigest()
                target=root/((arm+"-"+h) if arm=="baseline" else (i+"-"+arm));target=target.with_suffix(".json")
                if not target.exists():
                    t=cap.trial.stamp();response=infer(b)
                    assert response["prompt"]==entry["prompt"] and response["tokens_evaluated"]==len(entry["ids"]) and not response["truncated"]
                    immutable(target,dict(arm=arm,prompt=entry["prompt"],body=body,sha256=h,started=t,finished=cap.trial.stamp(),response=response))
                cached=read(target);assert cached["body"]==body and cached["prompt"]==entry["prompt"]
                records.append(dict(id=i,arm=arm,raw=ref(target)))
    immutable(DEV/"links.json",records)


def run():
    reg=register();DEV.mkdir(exist_ok=True);end=DEV/"end.json"
    if end.exists():return ref(end)
    sys.path.insert(0,str(cap.trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief-order-7b-",ignore_cleanup_errors=True) as t:
        for v,pkg in ARCHIVES.items():
            home=Path(t).resolve()/v;home.mkdir();candidate_env.CANDIDATE=pkg;candidate_env.stage(home,"trial")
            def start(action):
                with (DEV/(action+"-"+v+".log")).open("ab") as log:
                    subprocess.run([sys.executable,"-I","-B","-X","utf8",SELF,action,home,v],cwd=home,stdout=log,stderr=log,check=True)
            if not (DEV/f"render-{v}.json").exists():start("render")
            if v=="036":start("native")
    files=[ref(p) for p in sorted((DEV/"native").glob("*.json"))];ln=read(DEV/"links.json")
    assert len(ln)==216 and {r["sha256"] for r in files}=={r["raw"]["sha256"] for r in ln}
    return immutable(end,dict(registration=reg,subject=ref(ASSET),renders={v:ref(DEV/f"render-{v}.json") for v in ARCHIVES},
                             raw=files,links=ref(DEV/"links.json"),resources=[ref(p) for p in sorted((DEV/"resources").glob("*.json"))],finished=cap.trial.stamp()))


if __name__=="__main__":
    if sys.argv[1:2]==["render"]:render(Path(sys.argv[2]).resolve(),sys.argv[3])
    elif sys.argv[1:2]==["native"]:native(Path(sys.argv[2]).resolve())
    elif sys.argv[1:]==["register"]:print(register())
    else:print(run())
