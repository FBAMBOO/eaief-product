"""Run the committed line index through 036's normal authorized identity regression input path."""
from contextlib import closing
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_identity_transfer_040 as prior
from line_index_041 import index_records
from line_index_projection_041 import project, install
from system_capability_gate_037 import WEIGHT, bind_host
from verify_system_budget_seal_029 import TOKENIZER
from verify_system_policy_seal import wire, now
from verify_system_reuse import OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent / "remediation-041/identity-regression"
HISTORY = OUT.parent / "remediation-040/identity-transfer"
PREVIOUS = OUT.parent / "remediation-040/identity-factor/end.json"
SELF = Path(__file__).resolve()
PINS = {"line_index_041.py": "5096170135cae661f581c5e9e7c10009b48cdc4573f757b935ee84044c82fc82",
        "line_index_projection_041.py": "e7edef9f6a63995ac13adc481d751cb013ab86c431ad4582b9435dae79c28ddc"}
FIELDS = ("kind", "text", "unit", "scope", "root", "valid_from", "valid_until", "known")


def original():
    end = read(HISTORY / "blind-native-036/end.json")
    reg = read(checked(end["registration"]))
    return end, reg, read(checked(end["versions"]["036"]))


def archive_renderer(package):
    parent = types.ModuleType("identity_index_036")
    parent.__path__ = []
    sys.modules[parent.__name__] = parent
    with ZipFile(checked(package)) as archive:
        for member in ("framed_choice", "choices"):
            name = parent.__name__ + "." + member
            module = types.ModuleType(name)
            module.__package__ = parent.__name__
            sys.modules[name] = module
            path = "src/eaief/context/" + member + ".py"
            exec(compile(archive.read(path), path, "exec"), module.__dict__)
    return module.fit_choice_prompt


def worker_source(path):
    source = checked(path).read_text(encoding="utf8")
    def replace(old, new):
        nonlocal source
        assert source.count(old) == 1, old
        source = source.replace(old, new)
    replace("sorted(read(public),key=lambda q:q['id'])[lane::3]", "sorted(read(public),key=lambda q:q['id'])")
    replace("                cases=[];materials={}", "                if not any(k[1:3]==(mode,arm) for k in changed):continue\n                cases=[];materials={}")
    replace("seed=42+order;key=(k,mode,arm,seed)", "seed=42+order;key=(k,mode,arm,seed)\n                                if key not in changed:continue")
    before = source.index("                                try:service.deliver(context)")
    after = source.index("                                row=dict(", before)
    source = source[:before] + source[after:]
    replace("withdrawal=dict(denied=denied,before=before,after=len(env['receiver']))",
            "withdrawal=dict(owner_set_allow_false=True,before=before,after=len(env['receiver']))")
    return source


def prepare():
    AREA.mkdir(parents=True, exist_ok=True)
    pins = {k: ref(SELF.with_name(k)) for k in PINS}
    assert {k:v["sha256"] for k,v in pins.items()} == PINS
    end, reg, batch = original()
    worker = AREA / "authorized_worker.py"
    code = worker_source(reg["worker"]).encode()
    if not worker.exists(): worker.write_bytes(code)
    assert worker.read_bytes() == code
    resolution = AREA / "packets.json"
    if not resolution.exists():
        fit = archive_renderer(reg["candidates"]["036"])
        qs = {q["id"]:q for q in read(checked(reg["public"]))}
        packets = []
        @lru_cache(maxsize=640)
        def cli(text):
            result = subprocess.run([TOKENIZER, "-m", WEIGHT, "--stdin", "--ids", "--no-bos", "--no-escape"],
                                    input=text.encode(), capture_output=True, check=True)
            return json.loads(result.stdout)
        for pin in batch["raw"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
                for key,mode,arm,seed,raw,h in db.execute("select id,mode,arm,seed,raw,sha256 from cells order by id,mode,arm,seed"):
                    assert sha256(raw).hexdigest() == h
                    old = json.loads(raw)
                    question = qs[key]["question"]
                    source = [wire({k:row[k] for k in FIELDS}).decode() for row in old["documents"]]
                    opts = qs[key]["orders"][seed-42]
                    assert opts == old["options"] == old["grant"]["choice_options"]
                    oldbody = old["receipt"]["body"]
                    def tokenize(text):
                        return oldbody["prompt"] if text == old["prompt"] else cli(text)
                    budget = old["grant"]["token_budget"]-old["grant"]["output_cap"]
                    assert fit(question,source,opts,tokenize,budget)[0] == old["prompt"]
                    prompt,info = project(fit,index_records,question,source,opts,tokenize,budget)
                    body = dict(oldbody,prompt=tokenize(prompt))
                    assert len(body["prompt"])+oldbody["n_predict"] <= 1024
                    packets.append(dict(id=key,mode=mode,arm=arm,seed=seed,old_raw=h,
                        prior_body=sha256(wire(oldbody)).hexdigest(),body_sha256=sha256(wire(body)).hexdigest(),
                        prompt_sha256=sha256(prompt.encode()).hexdigest(),tokens=len(body["prompt"]),
                        changed=(prompt!=old["prompt"]),index=info.get("line_index_tokens")))
        assert len(packets) == 288
        immutable(resolution, sorted(packets,key=lambda r:(r["id"],r["mode"],r["arm"],r["seed"])))
    return resolution, pins, worker


def register():
    inputs,pins,worker = prepare()
    end, reg, batch = original()
    path = AREA / "registration.json"
    return immutable(path,dict(registered_at=read(path)["registered_at"] if path.exists() else now(),
        program=ref(SELF),scorer=ref(SELF.with_name("verify_identity_index_041.py")),source_programs=pins,
        history=ref(HISTORY/"blind-native-036/end.json"),history_registration=end["registration"],prior_public=reg["public"],
        source=reg["source"],parent_worker=reg["worker"],generated_worker=ref(worker),normal_runner=ref(Path(prior.__file__).resolve()),
        public=reg["public"],candidates={"041":reg["candidates"]["036"]},descriptor=reg["descriptor"],weights=reg["weights"],
        historical_review=ref(HISTORY/"review/identity-case-review.json"),packets=ref(inputs),predecessor=PREVIOUS.relative_to(OUT.parents[3]).as_posix(),
        method="Known 040 identity regression. 24 questions, two regimes, two arms, three letter orders. Retain old same-key native response only on identical request bytes, question, options, document and settings. Execute every changed request through staged 036 package with registered 041 projection. Single 7B CPU8/8, 1024/2. Reuse supplies no new live receipt. Runtime grants are opened through the normal scoped service; each fresh key ends with owner grant withdrawal.",
        criterion="Cluster bootstrap six families, 10000 draws seeded 9246, exact lower order statistic 249, upper 9749; lower >= -0.05 per regime. Report all four states, opposite decisions and 036 transitions. This known panel does not grant formal F4."))


def worker(home):
    reg = read(AREA/"registration.json")
    assert reg["generated_worker"] == ref(AREA/"authorized_worker.py") and reg["program"] == ref(SELF)
    resources = AREA/"resources"; resources.mkdir(exist_ok=True)
    bind_host(home,resources)
    sys.path[:0]=[str(home/"src"),str(home/"tests/context")]
    import eaief.context.choices as choices
    assert Path(choices.__file__).resolve() == home/"src/eaief/context/choices.py"
    install(choices,index_records)
    def guard(event,args):
        if event=="open" and isinstance(args[0],str) and "independent-oracles" in Path(args[0]).parts:
            raise PermissionError("Inference uses public inputs only")
    sys.addaudithook(guard)
    os.environ["EAIEF_NATIVE_HOST_PROFILE"]="choice-1024-2"
    changed={(r["id"],r["mode"],r["arm"],r["seed"]) for r in read(checked(reg["packets"])) if r["changed"]}
    scope={**vars(prior.engine),"RUN":AREA,"PANEL":HISTORY/"blind","changed":changed}
    file=checked(reg["generated_worker"])
    exec(compile(file.read_bytes(),str(file),"exec"),scope)
    scope["worker"](home,"041",0)


def run():
    reg=read(checked(register()))
    prior_end=ref(PREVIOUS)
    out=AREA/"041";out.mkdir(exist_ok=True)
    if (AREA/"end.json").exists():return ref(AREA/"end.json")
    start=AREA/"start.json"
    immutable(start,dict(registration=ref(AREA/"registration.json"),predecessor=prior_end,
        started=read(start)["started"] if start.exists() else now()))
    with TemporaryDirectory(prefix="eaief-041-identity-",ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve();prior.engine.candidate_env.CANDIDATE=checked(reg["candidates"]["041"])
        prior.engine.candidate_env.stage(home,"trial")
        shutil.copyfile(checked(reg["public"]),home/"public.json")
        shutil.copyfile(checked(reg["source"]),home/"records.sqlite")
        with (AREA/"native.log").open("ab") as log:
            subprocess.run([prior.engine.SERVICE,"-I","-B","-X","utf8",SELF,"worker",home],cwd=prior.engine.TEMP,stdout=log,stderr=log,check=True)
    raw=out/"lane-0.sqlite"
    with closing(sqlite3.connect(raw.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        expected=sum(k["changed"] for k in read(checked(reg["packets"])))
        assert db.execute("select count(*) from cells").fetchone()==(expected,)
    return immutable(AREA/"end.json",dict(registration=ref(AREA/"registration.json"),start=ref(start),sealed_at=now(),
        raw=ref(raw),new_native=expected,old_exact=288-expected,
        resources=[ref(p) for p in sorted((AREA/"resources").glob("resources-*.json"))]))


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]: worker(Path(sys.argv[2]).resolve())
    elif sys.argv[1:]==["prepare"]: print(prepare()[0])
    elif sys.argv[1:]==["register"]: print(register())
    else: print(run())
