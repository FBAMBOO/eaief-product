"""Test the predeclared 035 source-boundary proposal with a real, fixed local model."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from propose_record_boundary_038 import AREA, ZIP, MEMBER, build, trial
from study_block_order_035 import read, wire
from system_choice_operations_025 import freeze

SELF = Path(__file__).resolve()
MODEL_PATH = trial.TMP / "eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"
GATE = trial.BASE / "remediation-035/review/overall-gate.json"


def register():
    import record_boundary_development_038 as fixtures
    proposal = build()
    fixtures.create()
    with ZipFile(ZIP) as z:
        pins = {k:sha256(z.read(k)).hexdigest() for k in (MEMBER,"src/eaief/context/framed_choice.py","tests/context/native_model.py")}
    reg = AREA / "registration.json"
    freeze(reg, dict(registered_at=read(reg)["registered_at"] if reg.exists() else trial.stamp(),
         candidate=trial.pin(ZIP), proposal=trial.pin(proposal), producer=trial.pin(SELF),
         proposal_builder=trial.pin(Path(__file__).with_name("propose_record_boundary_038.py")),
         data_author=trial.pin(Path(fixtures.__file__).resolve()), public=trial.pin(AREA/"public.json"), rubric=trial.pin(AREA/"rubric.json"),
         members=pins, weight=read(GATE)["model_sha256"], seed=42, n_predict=2, max_total_tokens=1024, temperature=0, calls=360,
         existing_study=trial.pin(Path(__file__).with_name("study_retrieval_field_index.py")),
         method="Same source text, metadata, question, choices, weights, native settings and token ceiling as the stable parent. If the unchanged full view fits, append line-indexed JSON null pointers or decoder failure positions only when that annotated form also fits. An unparseable row alone establishes neither denial nor grant. Worker receives only question, options and supplied source.",
         criteria=["Strictly more correct on null plus partial business states combined, and neither state declines.",
                   "No business state declines; complete counterfactual pairs (valid/null, valid/partial) do not decline.",
                   "No source-identity group declines separately by root/scope and null/partial. The entire business panel strictly improves.",
                   "Verify exact remaining bytes, token grant and unchanged no-retrieval route on every item. An ineligible candidate is rejected."]))
    return reg


def worker(home,lane):
    reg = read(AREA / "registration.json")
    for key in ("candidate","proposal","producer","public"):
        assert trial.pin(trial.ROOT / reg[key]["path"]) == reg[key]
    blocked = {(trial.ROOT / reg[k]["path"]).resolve() for k in ("rubric","data_author")}
    def guard(event,args):
        if event == "open" and isinstance(args[0],str) and Path(args[0]).resolve() in blocked:
            raise PermissionError("Answer material is outside the native worker")
    sys.addaudithook(guard)
    sys.path[:0] = [str(home/"src"), str(home/"tests/context")]
    from eaief.context.choices import fit_choice_prompt
    from native_model import LocalModel
    for name,digest in reg["members"].items():
        assert sha256((home/name).read_bytes()).hexdigest() == digest
    proposed = {"__name__":"eaief.context.boundary_proposal", "__package__":"eaief.context"}
    exec(compile((AREA/"candidate-choices.py").read_bytes(),"<sealed-boundary>","exec"),proposed)
    engine = LocalModel(home/".runtime/verified",trial.TMP/"e3q11-llama",MODEL_PATH)
    assert engine.weights_sha256 == reg["weight"]
    root=AREA/"native";root.mkdir(exist_ok=True)
    with engine.server(profile="choice-1024-2") as infer:
        for item in read(AREA/"public.json")[lane::2]:
            def args(doc):
                return item["question"], [wire(doc).decode()], item["options"], engine.tokenize, 1022
            source = args(item["doc"])
            ordinary,old = fit_choice_prompt(*source)
            annotated,new = proposed["fit_choice_prompt"](*source)
            assert old["layout"] == "full" and new["layout"] in ("full","source_limits")
            absent = args(dict(item["doc"],text="No retrieved records."))
            baseline = fit_choice_prompt(*absent)[0]
            assert proposed["fit_choice_prompt"](*absent)[0] == baseline
            if annotated != ordinary:
                # With headroom for only the original request, the candidate retains the original request exactly.
                smaller=(*source[:-1],len(engine.tokenize(ordinary)))
                assert proposed["fit_choice_prompt"](*smaller) == fit_choice_prompt(*smaller)
            for arm,prompt in (("ordinary",ordinary),("annotated",annotated),("baseline",baseline)):
                name=root/(item["id"]+"-"+arm+".json")
                if name.exists(): continue
                ids=engine.tokenize(prompt)
                assert len(ids) + reg["n_predict"] <= reg["max_total_tokens"]
                body=dict(prompt=ids,seed=reg["seed"],temperature=reg["temperature"],grammar="root ::= [ABC]",stop=["\n"],cache_prompt=False,n_predict=reg["n_predict"])
                start=trial.stamp(); result=infer(wire(body))
                assert not result["truncated"] and result["prompt"]==prompt and result["tokens_evaluated"]==len(ids)
                freeze(name,dict(id=item["id"],arm=arm,prompt=prompt,body=body,wire_sha256=sha256(wire(body)).hexdigest(),response=result,started=start,finished=trial.stamp()))


def run():
    reg=register()
    end=AREA/"end.json"
    if end.exists(): return trial.pin(end)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    with TemporaryDirectory(prefix="eaief-bound038-",ignore_cleanup_errors=True) as temp:
        home=Path(temp).resolve();candidate_env.CANDIDATE=ZIP;candidate_env.stage(home,"trial")
        def start(lane):
            with (AREA/f"worker-{lane}.log").open("ab") as log:
                subprocess.run([sys.executable,"-I","-B","-X","utf8",SELF,"worker",home,str(lane)],cwd=home,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=2) as pool:list(pool.map(start,(0,1)))
    raws=[trial.pin(p) for p in sorted((AREA/"native").glob("*.json"))]
    assert len(raws)==read(reg)["calls"]
    freeze(end,dict(registration=trial.pin(reg),raw=raws,sealed_at=trial.stamp()))
    return trial.pin(end)


if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:worker(Path(sys.argv[2]),int(sys.argv[3]))
    elif sys.argv[1:]==["register"]:print(register())
    else:print(run())
