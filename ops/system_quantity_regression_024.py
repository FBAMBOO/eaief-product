"""Rerun the published Q06 control and typed reference answers against release 024."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_joint as joint
from reference_dispatch import ref, read
from system_dispatch import frozen_file, encoded

study=joint.study
previous=joint.OUT.parent/"q06-release-018"
output=previous.parent/"q06-release-024"


def run():
    output.mkdir(exist_ok=True)
    package=output.parents[1]/"release-024/candidate/EAIEF-REF.zip"
    candidate=ref(package)
    ledger=read(ref(output.parents[1]/"dispatch/current.json"))["ledger"]
    scope=read(ledger)["nodes"]["ENTRY-I-EVALUATION"]
    assert scope["state"]=="AUTO_ADMITTED"
    regfile=output/"protocol.json"
    if regfile.exists():
        reg=ref(regfile)
        p=read(reg)
        assert p["candidate"]==candidate and p["driver"]==ref(Path(__file__).resolve())
    else:
        prior=ref(previous/"protocol.json")
        p=dict(read(prior),candidate=candidate,delta=ref(package.with_name("build.json")),version="024",
               parent=prior,driver=ref(Path(__file__).resolve()),approved_scope=scope["receipt"],ledger=ledger,registered_at=study.stamp())
        reg=frozen_file(regfile,encoded(p))
    for name,field in (("questions.json","question_sha256"),("answers.json","answer_sha256")):
        assert frozen_file(output/name,(previous/name).read_bytes())["sha256"]==p[field]
    if (output/"result.json").exists():
        return
    assert not (output/"start.json").exists(),"A previous attempt has its own record"
    frozen_file(output/"start.json",encoded(dict(protocol=reg,at=study.stamp())))
    with TemporaryDirectory(prefix="eaief-quantity-024-") as scratch:
        work=Path(scratch).resolve()
        home=work/"product"
        with ZipFile(package) as archive:
            for name,expected in json.loads(archive.read("inventory.json")).items():
                assert (home/name).resolve().is_relative_to(home) and study.sha256(archive.read(name)).hexdigest()==expected
                archive.extract(name,home)
        res=subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,home,work],cwd=study.ROOT,capture_output=True)
        (output/"run.log").write_bytes(res.stdout+res.stderr)
        res.check_returncode()
        for name in ("native-responses.jsonl.gz","raw/predictions.jsonl.gz","raw/receiver.jsonl.gz","raw/denials.jsonl.gz","raw/measurement.json"):
            shutil.copyfile(work/name,output/Path(name).name)
    names=("native-responses.jsonl.gz","predictions.jsonl.gz","receiver.jsonl.gz","denials.jsonl.gz","measurement.json","raw.json")
    seal=frozen_file(output/"committed-output.json",encoded(dict(at=study.stamp(),files={n:ref(output/n) for n in names})))
    sys.path.insert(0,str(study.CONTEXT))
    from score_panels import score
    metrics=score(output,output/"questions.json",output/"answers.json")
    arms={k:dict(pass_all=v["meets_local_margin"] and v["meets_saving_target"] and min(v["family_paired_deltas"].values())>=-0.05)
          for k,v in metrics["metrics"].items() if k in ("lexical","reference")}
    frozen_file(output/"result.json",encoded(dict(finished=study.stamp(),protocol=reg,outputs=seal,raw_metrics=metrics,by_arm=arms)))


if __name__=="__main__":
    if len(sys.argv)==3:
        joint.OUT=output
        joint.execute(*map(Path,sys.argv[1:]))
    else:
        run()
