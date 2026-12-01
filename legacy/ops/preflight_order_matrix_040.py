"""Prepare and reopen every 036/7B matrix input through the installed, source-authorized product; never deliver."""
from contextlib import closing
from hashlib import file_digest,sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from study_order_capability_040 import AREA,ASSET,ARCHIVES,cap
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable

HERE=AREA/"matrix"
PREFLIGHT=HERE/"preflight"
OLD=cap.AREA/"matrix"
ZIP=ARCHIVES["036"]
SELF=Path(__file__).resolve()
TASKS=cap.gate.reference
TRIAL=cap.trial


def protocol():
    previous=ref(OLD/"protocol.json")
    original=read(checked(previous));prior_review=ref(OLD/"design-review.json")
    assert read(checked(prior_review))["protocol"]==previous
    subject=read(ASSET)
    assert subject["candidate"]==ref(ZIP) and subject["previous_descriptor"]==original["descriptor"]
    assert original["cost_ceiling"]==dict(input_plus_output_tokens=1024,output_tokens=2,external_usd=0)
    for mode in TASKS.MODES:
        s=original["sources"][mode]
        manifest=read(checked(s["frozen_fields"]["population"]))
        assert all(manifest[k]==original[key] for k,key in (("variants","arms"),("task_ids","tasks"),("seeds","seeds")))
        assert len(original["arms"])==14 and len(original["tasks"])==24 and original["seeds"]==[42,43,44]
    path=HERE/"protocol.json"
    HERE.mkdir(exist_ok=True,parents=True)
    meta=read(checked(original["dataset"]))
    assert all(set(v)=={"prompt","domains"} for v in meta.values())
    immutable(HERE/"public-task-metadata.json",meta)
    with ZipFile(ZIP) as archive:
        members={k:sha256(archive.read(k)).hexdigest() for k in
                 ("src/eaief/context/__init__.py","src/eaief/context/choices.py","tests/context/native_model.py","tests/context/context_fixture.py")}
    return immutable(path,dict(registered_at=read(path)["registered_at"] if path.exists() else TRIAL.stamp(),
        driver=ref(SELF),candidate=ref(ZIP),descriptor=ref(ASSET),members=members,source_builder=original["source_builder"],
        prior_matrix=previous,prior_design_replay=prior_review,sources=original["sources"],dataset=ref(HERE/"public-task-metadata.json"),
        tasks=original["tasks"],arms=original["arms"],seeds=original["seeds"],reused_arms=original["reused_arms"],
        fresh_arms=original["fresh_arms"],cost_ceiling=original["cost_ceiling"],per_regime=1008,
        primary=288,new_model_keys=1728,denominator=2016,entry_condition="Require the independently verified current development, qualification original, qualification blind and both frozen noninferiority bounds, then issue admission automatically. A diagnostic run is never eligible."))


def worker(home,mode,lane):
    plan=read(HERE/"protocol.json")
    assert plan["driver"]==ref(SELF) and plan["candidate"]==ref(ZIP)
    for member,pin in plan["members"].items():assert sha256((home/member).read_bytes()).hexdigest()==pin
    sub=read(checked(plan["descriptor"]))
    cap.DESCRIPTOR=ASSET
    engine=cap.bind_host(home)(home/".runtime/verified",TRIAL.TMP/"e3q11-llama",cap.WEIGHT)
    assert engine.weights_sha256==sub["assets"]["weights"]
    sys.path[:0]=[str(home/"src"),str(home/"tests/context"),str(checked(plan["source_builder"]).parent)]
    from context_fixture import authority
    from eaief.context import ContextService
    import eaief.context as ordinary
    from sim_sources import packet
    assert Path(ordinary.__file__).resolve()==home/"src/eaief/context/__init__.py"
    def prohibit_server(event,args):
        if event=="subprocess.Popen" and "llama-server" in str(args[0]).lower():
            raise RuntimeError("Input-only preflight cannot launch a native receiver")
    sys.addaudithook(prohibit_server)
    metadata=read(checked(plan["dataset"]))
    TRIAL.OLD=TASKS.prior(mode)
    cases=TRIAL.original(lane)
    dest=PREFLIGHT/mode/f"lane-{lane}.json"
    rows=[]; recipes=[]
    with TemporaryDirectory(prefix="eaief-036-matrix-context-",ignore_cleanup_errors=True) as temp, \
         closing(sqlite3.connect(checked(plan["sources"][mode]["frozen_fields"]["synthetic_sources"]).as_uri()+"?mode=ro&immutable=1",uri=True)) as source:
        work=Path(temp)
        with authority(home/".runtime/verified",TRIAL.TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",work,cases) as scope:
            svc=ContextService(scope["catalog"],scope["gate"],work/"prepared.sqlite",engine.tokenize,scope["resolve_credential"])
            for case in cases:
                t,a=case["task"],case["arm"]
                q=metadata[t]
                assert case["question"]==q["prompt"]+" Choose the outcome consistent with this request and the scoped records."
                sql=[];source.set_trace_callback(sql.append)
                bits,pins,ops=packet(source,t,q["prompt"],q["domains"],a)
                source.set_trace_callback(None)
                assert all(s.lstrip().lower().startswith("select") for s in sql) and bool(sql)==(a!="baseline")
                text="\n".join(bits);document=(text[:640] if mode=="fixed" else text) or "No retrieved records."
                assert case["snap"]["items"][0]["text"]==document
                recipes.append(dict(task=t,arm=a,statements=sql,source_pins=pins,operations=ops,source_length=len(text)))
                for revision,(seed,args) in enumerate(sorted(case["seeds"].items()),2):
                    options,prior,old,old_pins,old_ops,old_size=args
                    assert (pins,ops,len(text))==(old_pins,old_ops,old_size)
                    controls={k:old[k] for k in ("seed","temperature","grammar","stop")}
                    assert old["n_predict"]==2 and controls["seed"]==seed
                    scope["grant"](case["case"],revision,dict(choice_options=options,prompt_suffix="",model_options=controls))
                    handle=svc.prepare(case["case"],case["question"],"full")
                    pkg=svc.reopen(handle);ids=engine.tokenize(pkg["prompt"])
                    [doc]=pkg["documents"]
                    assert doc["text"]==document and doc["approved"] and doc["scope"]==case["case"]
                    rows.append(dict(task=t,arm=a,seed=seed,context_revision=handle["revision"],prior_input=prior,
                        options=options,evidence=doc,prompt=pkg["prompt"],native_ids=ids,rendering=pkg["choice_rendering"],
                        input_tokens=len(ids),fits=len(ids)+2<=1024))
            assert scope["receiver"]==[]
    immutable(dest,dict(protocol=ref(HERE/"protocol.json"),regime=mode,lane=lane,recipes=recipes,keys=rows,
                        receiver_count=0,source_access="SQLite mode=ro&immutable=1"))


def run():
    reg=protocol();PREFLIGHT.mkdir(exist_ok=True)
    end=PREFLIGHT/"end.json"
    if end.exists():
        r=read(end); assert r["registration"]==reg
        for p in r["lanes"]:checked(p)
        return ref(end)
    sys.path.insert(0,str(TRIAL.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    begin=TRIAL.stamp();lanes=[]
    with TemporaryDirectory(prefix="eaief-preflight-036-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        for mode in TASKS.MODES:
            (PREFLIGHT/mode).mkdir(exist_ok=True)
            for index in range(3):
                file=PREFLIGHT/mode/f"lane-{index}.json"
                if not file.exists():
                    with file.with_suffix(".log").open("ab") as log:
                        subprocess.run([TRIAL.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,mode,str(index)],cwd=home,stdout=log,stderr=log,check=True)
                lanes.append(ref(file))
    return immutable(end,dict(registration=reg,started=begin,finished=TRIAL.stamp(),lanes=lanes))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),sys.argv[3],int(sys.argv[4]))
    else:print(run())
