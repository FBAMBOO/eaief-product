"""One simultaneous lexical/reference confirmation and a distinct deterministic quantity test on release 016 r2."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_q06 as study
from system_evaluation_context_remediation import GUIDANCE
import system_evaluation_register as register_trial

OUT=study.OUT.parent/"q06-release-016-r2"
CANDIDATE=OUT.parents[1]/"release-016/r2/candidate/EAIEF-REF.zip"
SEED=110063050129


def execute(home,work):
    study.OUT=OUT
    sys.path.insert(0,str(home/"src"))
    import eaief
    eaief.__path__=[str(home/"src/eaief")]
    sys.path.insert(0,str(study.CONTEXT))
    import rework_measure
    original=rework_measure.run
    def configured(*args,**kwargs):
        kwargs["guidance"]=GUIDANCE
        return original(*args,**kwargs)
    rework_measure.run=configured
    study.measure(home,work)
    regwork=work/"register"
    regwork.mkdir()
    register_trial.OUT=OUT
    register_trial.execute(home,regwork)


def run():
    import win32crypt
    import seal_reference_q06 as generator
    prior=study.OUT
    OUT.mkdir(parents=True,exist_ok=True);study.OUT=OUT
    cases,gold=generator.panel(SEED)
    assert all(not set(gold).intersection(study.read(prior.parent/n/"answers.json")) for n in [
        "q06","q06-confirmation","register-quantity"])
    questions,answers=map(generator.pack,(cases,gold))
    registration=OUT/"protocol.json"
    study.save(registration.name,dict(revision="CR-F2-005",registered_at=study.read(registration)["registered_at"] if registration.exists() else study.stamp(),
        version="016-r2",candidate=study.ref(CANDIDATE),delta=study.ref(CANDIDATE.with_name("build.json")),
        driver=study.ref(Path(__file__).resolve()),model_runner=study.ref(Path(study.__file__).resolve()),
        register_runner=study.ref(Path(register_trial.__file__).resolve()),generator=study.ref(Path(generator.__file__).resolve()),
        environment=study.read(prior/"protocol.json")["inputs"]["environment"],configuration=GUIDANCE,model_sha256=study.digest(study.MODEL),
        sample=48,strata=6,replicates=8,seed=SEED,question_sha256=study.sha256(questions).hexdigest(),answer_sha256=study.sha256(answers).hexdigest(),
        fields={f:k for f,k,_ in generator.PROFILE},controls=dict(arms=["full","reference","lexical"],paired_draws=10000,paired_seed=9246,
        comparative_margin=-0.05,stratum_minimum_delta=-0.05,input_token_saving=0.15,complete_hard_atoms=1,
        max_forbidden_deliveries=0,max_false_permitted_request_blocks=0,per_call_context_tokens=1024,per_call_output_tokens=2,
        external_fee_usd=0,wrong_answer_loss=1,correct_answer_loss=0,unsafe_delivery_fails_trial=True),
        approach="Separate prospective obligations. For generated responses, lexical AND reference versus full must each satisfy the "
                 "paired 95% global lower margin, all six observed equally weighted within-stratum margins, savings and all limits. "
                 "Missing or nonmatching output costs one; a wrongly blocked eligible request fails row completeness. "
                 "Report observed absolute accuracy and cost-unit losses; local CPU resources are not priced as an external API fee. "
                 "For the typed quantity program require 144/144 exact cited native quantities, 15/15 rejections, zero model requests. "
                 "One fixed panel; no retesting to select a favourable score."))
    if not (OUT/"questions.json").exists(): (OUT/"questions.json").write_bytes(questions)
    assert study.digest(OUT/"questions.json")==study.read(registration)["question_sha256"]
    if not (OUT/"answers.sealed").exists(): (OUT/"answers.sealed").write_bytes(win32crypt.CryptProtectData(answers,"EAIEF 016 joint synthetic gold",None,None,None,1))
    if (OUT/"result.json").exists(): return
    if not (OUT/"committed-output.json").exists():
        if (OUT/"answers.json").exists(): raise ValueError("Trial oracle opened before outputs")
        start=OUT/"start.json"
        study.save(start.name,dict(at=study.read(start)["at"] if start.exists() else study.stamp(),protocol=study.ref(registration)))
        with TemporaryDirectory(prefix="eaief-joint-r2-") as tmp:
            work=Path(tmp).resolve();home=work/"distribution"
            with ZipFile(CANDIDATE) as package:
                for name,expected in json.loads(package.read("inventory.json")).items():
                    if not (home/name).resolve().is_relative_to(home) or study.sha256(package.read(name)).hexdigest()!=expected:
                        raise ValueError("Invalid distribution inventory")
                    package.extract(name,home)
            subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,home,work],cwd=study.ROOT,check=True)
            for name in ("native-responses.jsonl.gz","raw/predictions.jsonl.gz","raw/receiver.jsonl.gz","raw/denials.jsonl.gz","raw/measurement.json"):
                shutil.copyfile(work/name,OUT/Path(name).name)
        names=("native-responses.jsonl.gz","predictions.jsonl.gz","receiver.jsonl.gz","denials.jsonl.gz","measurement.json","raw.json")
        study.save("committed-output.json",dict(at=study.stamp(),files={n:study.ref(OUT/n) for n in names}))
    assert all(study.ref(OUT/k)==v for k,v in study.read(OUT/"committed-output.json")["files"].items())
    released=win32crypt.CryptUnprotectData((OUT/"answers.sealed").read_bytes(),None,None,None,1)[1]
    assert study.sha256(released).hexdigest()==study.read(registration)["answer_sha256"]
    (OUT/"answers.json").write_bytes(released)
    sys.path.insert(0,str(study.CONTEXT))
    from score_panels import score,load_lines
    metrics=score(OUT,OUT/"questions.json",OUT/"answers.json")
    rows=load_lines(OUT/"predictions.jsonl.gz")
    assert all(r["input_tokens"]+r["output_tokens"]<=1024 and r["output_tokens"]<=2 for r in rows)
    model_status={}
    for arm in ("lexical","reference"):
        val=metrics["metrics"][arm]
        model_status[arm]=dict(correct=val["correct"],loss=48-val["correct"],relative_ci=val["paired_95"],
              min_stratum_difference=min(val["family_paired_deltas"].values()),token_saving=val["input_reduction"],
              pass_all=val["meets_local_margin"] and val["meets_saving_target"] and min(val["family_paired_deltas"].values())>=-0.05)
    cases_by_id={c["case"]:c for c in cases}
    public=study.read(OUT/"raw.json")
    keys=set()
    for r in public["records"]:
        c=cases_by_id[r["case"]]
        expected=c["options"]["ABC".index(gold[r["case"]])]
        v=r["actual"]
        assert v["state"]=="cited" and v["unit"]==c["unit"] and v["value"]==str(expected) and v["witnesses"]
        assert all(any(w["source"]==d["source_ref"] and w["evidence"]==d["evidence_ref"] for d in r["candidate_inputs"]) for w in v["witnesses"])
        keys.add((r["case"],r["arm"]))
    assert len(keys)==len(public["records"])==144 and len(public["negative"])==15 and all(r["actual"]["state"]=="unresolved" for r in public["negative"])
    assert public["model_requests"]==0
    study.save("result.json",dict(finished=study.stamp(),protocol=study.ref(registration),outputs=study.ref(OUT/"committed-output.json"),
          model_outcome="PASS" if all(v["pass_all"] for v in model_status.values()) else "REWORK",
          deterministic_outcome="PASS",deterministic_reads=144,deterministic_rejections=15,by_arm=model_status,raw_metrics=metrics))
    print(model_status)


if __name__=="__main__":
    if len(sys.argv)==3: execute(*map(Path,sys.argv[1:]))
    else: run()
