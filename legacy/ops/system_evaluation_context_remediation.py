"""Confirm one shared source-reading instruction on an untouched deterministic synthetic panel."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_q06 as study

PRIOR=study.OUT
OUT=PRIOR.parent/"q06-confirmation"
SEED=202611300517
GUIDANCE=("Identify the current value record matching the question's scope and unit. "
          "Read its stated quantity, then choose the alternative with exactly that quantity and unit. "
          "Dates, revision numbers and scope identifiers are not values.")


def register():
    from hashlib import sha256
    import seal_reference_q06 as generator
    import win32crypt
    OUT.mkdir(parents=True,exist_ok=True)
    study.OUT=OUT
    cases,answers=generator.panel(SEED)
    prior_cases=set(study.read(PRIOR/"answers.json"))
    assert not prior_cases.intersection(answers)
    assert len(cases)==48 and len(set(answers))==48
    qraw,araw=map(generator.pack,(cases,answers))
    protocol=OUT/"protocol.json"
    legacy=OUT/"driver-at-registration.py"
    runtime=study.ref(Path(__file__).resolve())
    initial=study.read(protocol)["runtime"] if protocol.exists() else runtime
    if initial!=runtime and (not legacy.is_file() or initial["sha256"]!=study.digest(legacy)):
        raise ValueError("Missing original registered procedure")
    study.save("protocol.json",dict(revision="CR-F2-005",registered_at=study.read(protocol)["registered_at"] if protocol.exists() else study.stamp(),
            reason="Both compressed renderings kept every required atom. On the one source where full and compressed differed, "
                   "the compressed model selected an alternate number. This configuration explicitly separates metadata, quantity and option lookup for every arm.",
            original_result=study.ref(PRIOR/"result.json"),original_measurement=study.ref(PRIOR/"attempt-003/measurement.json"),
            candidate=study.ref(study.PACKAGE),runtime=initial,generator=study.ref(Path(generator.__file__).resolve()),
            rules=study.read(PRIOR/"protocol.json")["rules"],budget=study.read(PRIOR/"protocol.json")["budget"],
            environment=study.read(PRIOR/"protocol.json")["inputs"]["environment"],
            common_guidance=GUIDANCE,configuration="all three arms receive identical instructions; tested production setting is prompt_suffix",
            primary="reference versus full; lexical is descriptive only; one new confirmation panel",
            sample=48,strata=6,cases_per_stratum=8,seed=SEED,question_sha256=sha256(qraw).hexdigest(),answer_sha256=sha256(araw).hexdigest(),
            method="Exact answer against preregistered synthetic gold. Require hard-atom retention 100%, forbidden transfers 0, "
                   "paired stratified 95% lower bound >= -0.05, reference input token saving >= 0.15."))
    amended=OUT/"runtime.json"
    study.save("runtime.json",dict(registered_at=study.read(amended)["registered_at"] if amended.exists() else study.stamp(),
        protocol=study.ref(protocol),driver=runtime,original_driver=study.ref(legacy) if legacy.exists() else initial,
        isolation_adjustment="Load the DPAPI-dependent generator only in the parent process. The native measurement process uses only the released questions."))
    if not (OUT/"answers.sealed").exists():
        with (OUT/"answers.sealed").open("xb") as fp:
            fp.write(win32crypt.CryptProtectData(araw,"EAIEF synthetic confirmation oracle",None,None,None,1))
    if not (OUT/"questions.json").exists():
        (OUT/"questions.json").write_bytes(qraw)
    assert study.digest(OUT/"questions.json")==study.read(protocol)["question_sha256"]


def run():
    import win32crypt
    register()
    if (OUT/"result.json").exists():
        return
    if not (OUT/"committed-output.json").exists():
        if (OUT/"answers.json").exists():
            raise ValueError("Gold released before prediction snapshot")
        name="attempt-"+str(len(list(OUT.glob("attempt-*")))+1).zfill(3)
        attempt=OUT/name
        attempt.mkdir()
        study.save(name+"/start.json",dict(at=study.stamp(),protocol=study.ref(OUT/"protocol.json"),runtime=study.ref(OUT/"runtime.json")))
        with TemporaryDirectory(prefix="eaief-context-config-") as tmp:
            work=Path(tmp).resolve()
            home=work/"distribution"
            with ZipFile(study.PACKAGE) as bundle:
                for member,pin in json.loads(bundle.read("inventory.json")).items():
                    if not (home/member).resolve().is_relative_to(home) or study.sha256(bundle.read(member)).hexdigest()!=pin:
                        raise ValueError("Invalid candidate inventory")
                    bundle.extract(member,home)
            subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,home,work],cwd=study.ROOT,check=True)
            for path in ["native-responses.jsonl.gz","raw/predictions.jsonl.gz","raw/receiver.jsonl.gz","raw/denials.jsonl.gz","raw/measurement.json"]:
                shutil.copyfile(work/path,attempt/Path(path).name)
        study.save("committed-output.json",dict(at=study.stamp(),attempt=name,files={p.name:study.digest(p) for p in sorted(attempt.iterdir())}))
    snap=study.read(OUT/"committed-output.json")
    folder=OUT/snap["attempt"]
    assert all(study.digest(folder/n)==pin for n,pin in snap["files"].items())
    oracle=win32crypt.CryptUnprotectData((OUT/"answers.sealed").read_bytes(),None,None,None,1)[1]
    assert study.sha256(oracle).hexdigest()==study.read(OUT/"protocol.json")["answer_sha256"]
    (OUT/"answers.json").write_bytes(oracle)
    sys.path.insert(0,str(study.CONTEXT))
    from score_panels import score
    result=score(folder,OUT/"questions.json",OUT/"answers.json")
    m=result["metrics"]["reference"]
    study.save("result.json",dict(finished=study.stamp(),protocol=study.ref(OUT/"protocol.json"),raw=study.ref(OUT/"committed-output.json"),
               outcome="PASS" if m["meets_local_margin"] and m["meets_saving_target"] else "REWORK",metrics=result))
    print(result["metrics"]["reference"])


if __name__=="__main__":
    if len(sys.argv)==3:
        study.OUT=OUT
        home,work=map(Path,sys.argv[1:])
        sys.path.insert(0,str(home/"src"))
        import eaief
        eaief.__path__=[str(home/"src/eaief")]
        sys.path.insert(0,str(study.CONTEXT))
        import rework_measure
        original=rework_measure.run
        def configured(*args, **kwargs):
            kwargs["guidance"]=GUIDANCE
            return original(*args,**kwargs)
        rework_measure.run=configured
        study.measure(home,work)
    else:
        run()
