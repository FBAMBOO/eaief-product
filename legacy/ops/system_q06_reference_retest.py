"""Replay the frozen Q06 regression panel on the installed 018 reference package."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_joint as joint
from system_evaluation_joint import study
from reference_dispatch import content, ref

PREVIOUS = joint.OUT
OUT = PREVIOUS.parent/"q06-release-018"


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    book=study.read(study.ROOT/study.read(OUT.parents[1]/"dispatch/current.json")["ledger"]["path"])
    candidate=book["reference_candidate"]
    if candidate!=ref(OUT.parents[1]/"release-018/candidate/EAIEF-REF.zip"):
        raise ValueError("Expected the installed 018 reference")
    base=study.read(PREVIOUS/"protocol.json")
    plan=dict(base, candidate=candidate, version="018", driver=ref(Path(__file__).resolve()),
              delta=ref((study.ROOT/candidate["path"]).with_name("build.json")), parent=ref(PREVIOUS/"protocol.json"),
              method="Regression on the previously published 48 fixed answers and all original thresholds",
              approved_scope=book["nodes"]["ENTRY-I-EVALUATION"]["receipt"],
              registered_at=study.read(OUT/"protocol.json")["registered_at"] if (OUT/"protocol.json").exists() else study.stamp())
    study.OUT=OUT
    study.save("protocol.json",plan)
    for name in ("questions.json","answers.json"):
        source=PREVIOUS/name
        if study.digest(source)!=plan["question_sha256" if name.startswith("questions") else "answer_sha256"]:
            raise ValueError("Changed fixed panel "+name)
        if not (OUT/name).exists():
            (OUT/name).write_bytes(source.read_bytes())
        if study.digest(OUT/name)!=study.digest(source):
            raise ValueError("Local panel copy differs")
    if (OUT/"result.json").exists():
        return
    if (OUT/"start.json").exists():
        raise ValueError("Incomplete prior attempt requires a separate registration")
    study.save("start.json",dict(at=study.stamp(),protocol=ref(OUT/"protocol.json")))
    with TemporaryDirectory(prefix="q06ref-") as scratch:
        work=Path(scratch).resolve()
        home=work/"product"
        content(candidate)
        with ZipFile(study.ROOT/candidate["path"]) as archive:
            for name,digest in json.loads(archive.read("inventory.json")).items():
                if not (home/name).resolve().is_relative_to(home) or study.sha256(archive.read(name)).hexdigest()!=digest:
                    raise ValueError("Package inventory mismatch")
                archive.extract(name,home)
        proc=subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,home,work],cwd=study.ROOT,capture_output=True)
        (OUT/"run.log").write_bytes(proc.stdout+proc.stderr)
        proc.check_returncode()
        for name in ("native-responses.jsonl.gz","raw/predictions.jsonl.gz","raw/receiver.jsonl.gz","raw/denials.jsonl.gz","raw/measurement.json"):
            shutil.copyfile(work/name,OUT/Path(name).name)
    files=["native-responses.jsonl.gz","predictions.jsonl.gz","receiver.jsonl.gz","denials.jsonl.gz","measurement.json","raw.json"]
    study.save("committed-output.json",dict(at=study.stamp(),files={n:ref(OUT/n) for n in files}))
    sys.path.insert(0,str(study.CONTEXT))
    from score_panels import score
    metrics=score(OUT,OUT/"questions.json",OUT/"answers.json")
    arms={k:dict(pass_all=v["meets_local_margin"] and v["meets_saving_target"] and min(v["family_paired_deltas"].values())>=-0.05)
          for k,v in metrics["metrics"].items() if k in ("lexical","reference")}
    study.save("result.json",dict(finished=study.stamp(),protocol=ref(OUT/"protocol.json"),outputs=ref(OUT/"committed-output.json"),
                                  raw_metrics=metrics,by_arm=arms))


if __name__=="__main__":
    if len(sys.argv)==3:
        joint.OUT=OUT
        joint.execute(*map(Path,sys.argv[1:]))
    else:
        run()
