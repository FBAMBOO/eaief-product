"""Isolate the 035 lossless JSON rendering on every original 7B discordance."""
from contextlib import closing
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_capability_gate_037 import AREA as CAP,DESCRIPTOR,ZIP,WEIGHT,bind_host,trial
from system_retrieval_envelope_diagnosis_033 import prompts
from verify_system_original_quality_025 import load
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_policy_seal import wire
from verify_system_reuse import read,ref,checked
from verify_system_root_causes_025 import immutable

AREA=trial.BASE/"remediation-040/serialized-source"
LAYOUT=AREA.parent/"layout"
IDENTITY_END=AREA.parent/"identity-transfer/blind-native-036/end.json"
ORDER_END=AREA.parent/"order-capability/gate/end.json"
SELF=Path(__file__).resolve()
FIELDS=("kind","known","root","scope","text","unit","valid_from","valid_until")


def exact_renderer():
    package=types.ModuleType("sealed_serial035");package.__path__=[]
    sys.modules[package.__name__]=package
    with ZipFile(ZIP) as z:
        for module in ("framed_choice","choices"):
            n=package.__name__+"."+module;m=types.ModuleType(n);m.__package__=package.__name__
            sys.modules[n]=m;path="src/eaief/context/"+module+".py";exec(compile(z.read(path),path,"exec"),m.__dict__)
        return m.choice_prompt,sha256(z.read("src/eaief/context/choices.py")).hexdigest()


def register():
    path=AREA/"registration.json"
    if path.exists():return ref(path)
    AREA.mkdir(parents=True,exist_ok=True)
    original=read(CAP/"review/overall-gate.json");source=read(CAP/"gate/end.json");prior=read(LAYOUT/"end.json")
    answerless=read(checked(read(checked(source["registration"]))["public_metadata"]))
    render,member=exact_renderer();packets=[];cached={}
    with closing(sqlite3.connect(checked(prior["raw"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as archive:
        for mode,scores in original["regimes"].items():
            rows=load(scores["evidence"])
            for task,seed in sorted(scores["harms"]+scores["gains"]):
                base,full=(rows[task,a,seed][1] for a in ("baseline","D_full"));prior_inputs=dict(prompts(base,full))
                q=answerless[task]["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                src={k:full["evidence"][0][k] for k in FIELDS};control={k:base["evidence"][0][k] for k in FIELDS}
                assert render(q,[wire(control).decode()],full["options"],expand=False)==base["prompt"]
                for contents,identity,view in product(("data","empty"),("original","neutral"),("expanded","json")):
                    doc=dict(src,text=src["text"] if contents=="data" else "No retrieved records.")
                    if identity=="neutral":doc.update(scope="item",root="snapshot/item")
                    label="_".join((contents,identity,view));key=contents+"_rows_first_plain"
                    if view=="json":p=render(q,[wire(doc).decode()],full["options"],expand=False)
                    else:
                        h,tail=prior_inputs[key].rsplit("\nSource attributes: ",1);attrs,tail=tail.split("\n",1)
                        obj=json.loads(attrs);obj.update(root=doc["root"],scope=doc["scope"])
                        p=h+"\nSource attributes: "+json.dumps(obj,ensure_ascii=False,sort_keys=True)+"\n"+tail
                    prior_hash=None
                    if view=="expanded" and identity=="original":
                        (b,h),=archive.execute("select raw,sha256 from cells where mode=? and task=? and seed=? and condition=?",(mode,task,seed,key))
                        assert sha256(b).hexdigest()==h and json.loads(b)["prompt"]==p
                        prior_hash=h
                    if p not in cached:
                        result=subprocess.run([TOKENIZER,"-m",WEIGHT,"--stdin","--ids","--no-bos","--no-escape"],input=p.encode(),capture_output=True,check=True)
                        cached[p]=len(json.loads(result.stdout))
                    packets.append(dict(mode=mode,task=task,seed=seed,contents=contents,identity=identity,view=view,condition=label,
                                        prompt=p,tokens=cached[p],prior_raw=prior_hash,original_full_raw=rows[task,"D_full",seed][0]))
    assert len(packets)==64 and sum(r["prior_raw"] is not None for r in packets)==16
    public=AREA/"packets.json";immutable(public,packets)
    return immutable(path,dict(registered_at=trial.stamp(),candidate=ref(ZIP),descriptor=ref(DESCRIPTOR),member_sha256=member,
        program=ref(SELF),scorer=ref(SELF.with_name("verify_serialized_source_040.py")),original_grade=ref(CAP/"review/overall-gate.json"),
        original=ref(CAP/"gate/end.json"),stored_expanded=ref(LAYOUT/"end.json"),expanded_grade=ref(LAYOUT/"review.json"),packets=ref(public),
        deferred_until=[ORDER_END.relative_to(trial.ROOT).as_posix(),IDENTITY_END.relative_to(trial.ROOT).as_posix()],
        controls=dict(input_plus_output=1024,n_predict=2,cpu_threads=8,parallel_receivers=1,external_usd=0),
        design="All and only the two harms and two gains per budget in the original same-weight 035 gate. Cross full versus empty body, original provenance versus one coherent neutral locator, and single-line archive JSON versus the actual records-first/plain expanded presentation. Keep the instruction, section order, original choices, other attributes, seed and native controls equal. Expanded+original anchors reuse only 16 byte-matched 7B receiver records. Execute each other condition once per key. Do not use altered provenance or empty text in a product.",
        criterion="Only data/original/json is eligible to be tested on untouched independent development questions. It must correct at least one of two historical harms and retain both historical gains separately in each budget. Refusals, timeouts or truncations receive zero and remain in the denominator. Diagnostic qualification by itself does not promote any product."))


def run():
    reg=register();end=AREA/"end.json"
    if end.exists():return ref(end)
    predecessor=[ref(p) for p in (ORDER_END,IDENTITY_END)]
    assert all(checked(ref_) for ref_ in predecessor)
    start=AREA/"start.json";old=read(start) if start.exists() else {}
    immutable(start,dict(registration=reg,predecessors=predecessor,started=old.get("started",trial.stamp())))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief-serial035-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        resources=AREA/"resources";resources.mkdir(exist_ok=True)
        engine=bind_host(home,resources)(home/".runtime/verified",trial.TMP/"e3q11-llama",WEIGHT)
        assert engine.weights_sha256==read(DESCRIPTOR)["assets"]["weights"]
        with closing(sqlite3.connect(AREA/"native.sqlite")) as db,engine.server(profile="choice-1024-2") as infer:
            db.execute("create table if not exists cells(mode,task,seed,condition,started,finished,raw blob,sha256,primary key(mode,task,seed,condition))")
            for p in read(checked(read(checked(reg))["packets"])):
                if p["prior_raw"] is not None:continue
                key=(p["mode"],p["task"],p["seed"],p["condition"])
                if db.execute("select 1 from cells where mode=? and task=? and seed=? and condition=?",key).fetchone():continue
                ids=engine.tokenize(p["prompt"]);assert len(ids)==p["tokens"]
                body=dict(prompt=ids,seed=p["seed"],temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)
                t=trial.stamp();obs=None;refusal=None
                if len(ids)+2<=1024:obs=infer(wire(body))
                else:refusal="frozen input/output ceiling"
                b=wire(dict(prompt=p["prompt"],body=body,response=obs,refusal=refusal,body_sha256=sha256(wire(body)).hexdigest()))
                with db:db.execute("insert into cells values(?,?,?,?,?,?,?,?)",(*key,t,trial.stamp(),b,sha256(b).hexdigest()))
            assert db.execute("select count(*) from cells").fetchone()==(48,)
    return immutable(end,dict(registration=reg,start=ref(start),finished=trial.stamp(),raw=ref(AREA/"native.sqlite"),
                             resources=[ref(p) for p in sorted((AREA/"resources").glob("resources-*.json"))]))


if __name__=="__main__":print(register() if sys.argv[1:]==["register"] else run())
