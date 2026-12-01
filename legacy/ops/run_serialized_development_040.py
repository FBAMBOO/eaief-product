"""Predeclare four presentations on the same fresh source. Start one 7B receiver only after causal admission."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing,contextmanager
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from seal_serialized_development_040 import AREA,BASE,PANEL,ARMS
from study_serialized_source_040 import DESCRIPTOR,WEIGHT,ZIP,bind_host,exact_renderer,prompts,trial
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_policy_seal import now,wire
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

SELF=Path(__file__).resolve()


def controls(ids,seed):
    return dict(prompt=ids,seed=seed,temperature=0,grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=2)


def prepare():
    commitment=ref(PANEL/"commitment.json");plan=read(checked(commitment))
    registration=AREA/"protocol.json"
    if registration.exists():
        p=read(registration)
        assert p["driver"]==ref(SELF) and p["commitment"]==commitment
        for key in ("packets","scorer","subject","candidate"):checked(p[key])
        return ref(registration)
    assert not (BASE/"review.json").exists()
    causal=read(checked(plan["prerequisite"]))
    assert causal["descriptor"]==ref(DESCRIPTOR) and causal["candidate"]==ref(ZIP)
    subject=read(DESCRIPTOR)
    with WEIGHT.open("rb") as f:assert file_digest(f,"sha256").hexdigest()==subject["assets"]["weights"]
    render,member=exact_renderer();packets=[];unique={}
    for sample in read(checked(plan["public"])):
        for mode in plan["modes"]:
            body=sample["doc"];document=dict(body,text=body["text"][:640] if mode=="fixed" else body["text"])
            empty=dict(body,text="No retrieved records.",root="snapshot/session",scope="session")
            for rotation,options in enumerate(sample["orders"]):
                seed=plan["seeds"][rotation];q=sample["question"]
                no_source=render(q,[wire(empty).decode()],options)
                orig=render(q,[wire(document).decode()],options)
                alt=dict(prompts(dict(prompt=no_source,options=options),dict(prompt=orig,options=options)))
                views={"baseline":no_source,"original_035":orig,"rows_first_plain":alt["data_rows_first_plain"],
                       "source_json":render(q,[wire(document).decode()],options,expand=False)}
                assert tuple(views)==ARMS and len(set(views.values()))==4
                for arm,text in views.items():
                    key=sha256(text.encode()).hexdigest()
                    assert unique.setdefault(key,text)==text
                    packets.append(dict(id=sample["id"],mode=mode,seed=seed,arm=arm,prompt=key))
    def tokenize(pair):
        key,text=pair
        obs=subprocess.run([TOKENIZER,"-m",WEIGHT,"--stdin","--ids","--no-bos","--no-escape"],input=text.encode(),
                           capture_output=True,check=True,timeout=45)
        ids=json.loads(obs.stdout)
        return key,dict(text=text,token_count=len(ids),token_id_sha256=sha256(wire(ids)).hexdigest())
    with ThreadPoolExecutor(max_workers=3) as pool:texts=dict(pool.map(tokenize,sorted(unique.items())))
    assert len(packets)==576 and {p["arm"] for p in packets}==set(ARMS)
    sealed=immutable(AREA/"input-packets.json",dict(keys=packets,prompts=texts))
    assert not (BASE/"review.json").exists()
    return immutable(registration,dict(registered_at=now(),commitment=commitment,causal_protocol=plan["prerequisite"],
        candidate=ref(ZIP),subject=ref(DESCRIPTOR),weight=subject["assets"]["weights"],driver=ref(SELF),
        scorer=ref(SELF.with_name("verify_serialized_development_040.py")),original_renderer_member=member,
        causal_renderer=ref(SELF.with_name("study_serialized_source_040.py")),expanded_control=ref(SELF.with_name("system_retrieval_envelope_diagnosis_033.py")),
        public=plan["public"],packets=sealed,logical_cells=len(packets),unique_rendered_texts=len(texts),
        maximum_input_tokens=max(v["token_count"] for v in texts.values()),model_generations=0))


def admission():
    path=BASE/"review.json"
    if not path.exists():raise PermissionError("Independent causal screen is pending")
    result=read(path);protocol=read(AREA/"protocol.json")
    if not result["eligible_for_new_development"]:raise PermissionError("Original paired causal screen did not pass")
    if not (result["registration"]==protocol["causal_protocol"] and result["candidate"]==protocol["candidate"]
            and result["descriptor"]==protocol["subject"] and result["eligible_form"]=="data_original_json"
            and result["program"]==ref(SELF.with_name("verify_serialized_source_040.py"))
            and all(x["passes"] for x in result["development_screen"].values())):
        raise PermissionError("Causal review is not the enrolled subject and intervention")
    seal=read(checked(result["sealed"]))
    assert result["sealed"]==ref(BASE/"end.json") and seal["registration"]==protocol["causal_protocol"]
    return ref(path)


@contextmanager
def slot():
    import msvcrt
    with (AREA/"slot.lock").open("a+b") as handle:
        if not handle.tell():handle.write(b"1");handle.flush()
        handle.seek(0);msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        try:
            other=subprocess.run(["tasklist","/FI","IMAGENAME eq llama-server.exe","/FO","CSV","/NH"],capture_output=True,check=True)
            if b"llama-server.exe" in other.stdout.lower():raise RuntimeError("The native receiver slot is occupied")
            yield
        finally:
            handle.seek(0);msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)


def worker(home):
    adm=admission();p=read(AREA/"protocol.json");start=read(AREA/"start.json")
    assert start["admission"]==adm and p["driver"]==ref(SELF) and p["candidate"]==ref(ZIP)
    materials=read(checked(p["packets"]))
    from seal_serialized_development_040 import KEY
    restricted={q.resolve() for q in (KEY,PANEL/"source.sqlite",PANEL/"oracle.bin",PANEL/"opened.json",SELF.with_name("verify_serialized_development_040.py"))}
    def exclude(event,args):
        if event=="open" and isinstance(args[0],str) and Path(args[0]).resolve() in restricted:
            raise PermissionError("Only sealed input packets are available during generation")
    sys.addaudithook(exclude)
    home=home.resolve();resources=AREA/"resources";resources.mkdir(exist_ok=True)
    engine=bind_host(home,resources)(home/".runtime/verified",trial.TMP/"e3q11-llama",WEIGHT)
    assert engine.weights_sha256==p["weight"]
    with slot(),closing(sqlite3.connect(AREA/"native.sqlite")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS calls(request_id TEXT PRIMARY KEY,started TEXT,ended TEXT,raw BLOB,sha256 TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS cells(case_id TEXT,mode TEXT,seed INTEGER,arm TEXT,request_id TEXT,PRIMARY KEY(case_id,mode,seed,arm))")
        with engine.server(profile="choice-1024-2") as infer:
            for item in materials["keys"]:
                key=item["id"],item["mode"],item["seed"],item["arm"]
                slot_info=materials["prompts"][item["prompt"]];text=slot_info["text"];ids=engine.tokenize(text)
                assert sha256(text.encode()).hexdigest()==item["prompt"] and len(ids)==slot_info["token_count"]
                assert sha256(wire(ids)).hexdigest()==slot_info["token_id_sha256"]
                body=controls(ids,item["seed"]);envelope=wire(body);request=sha256(envelope).hexdigest()
                already=db.execute("SELECT request_id FROM cells WHERE case_id=? AND mode=? AND seed=? AND arm=?",key).fetchone()
                if already:
                    assert already==(request,)
                    continue
                with db:
                    existing=db.execute("SELECT raw,sha256 FROM calls WHERE request_id=?",(request,)).fetchone()
                    if existing:
                        assert sha256(existing[0]).hexdigest()==existing[1] and json.loads(existing[0])["body"]==body
                    else:
                        began=now();observation=infer(envelope) if len(ids)+2<=1024 else None;ended=now()
                        raw=wire(dict(request=request,prompt=text,body=body,response=observation,
                                      refused=observation is None,weight=p["weight"]))
                        db.execute("INSERT INTO calls VALUES(?,?,?,?,?)",(request,began,ended,raw,sha256(raw).hexdigest()))
                    db.execute("INSERT INTO cells VALUES(?,?,?,?,?)",(*key,request))
        assert db.execute("SELECT count(*) FROM cells").fetchone()==(576,)


def run():
    protocol=prepare();adm=admission();end=AREA/"end.json"
    if end.exists():
        e=read(end);assert e["admission"]==adm and e["protocol"]==protocol;checked(e["raw"]);return ref(end)
    start=AREA/"start.json"
    header=immutable(start,dict(protocol=protocol,admission=adm,causal_end=ref(BASE/"end.json"),
        started=read(start)["started"] if start.exists() else now()))
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"));import candidate_env
    with TemporaryDirectory(prefix="eaief-serial-development-040-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        with (AREA/"worker.log").open("ab") as log:
            subprocess.run([sys.executable,"-I","-B","-X","utf8",SELF,"worker",home],stdout=log,stderr=log,check=True,cwd=home)
    return immutable(end,dict(protocol=protocol,admission=adm,start=header,sealed_at=now(),candidate=ref(ZIP),
        subject=ref(DESCRIPTOR),raw=ref(AREA/"native.sqlite"),resources=[ref(p) for p in sorted((AREA/"resources").glob("resources-*.json"))]))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]))
    elif sys.argv[1:]==["run"]:print(run())
    else:print(prepare())
