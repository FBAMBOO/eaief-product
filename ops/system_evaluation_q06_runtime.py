"""Run the registered Q06 study with the complete product namespace bound to the verified ZIP."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_evaluation_q06 as study


def run():
    plan=study.register()
    runtime=study.OUT/"runtime.json"
    source=study.ref(Path(__file__).resolve())
    study.save("runtime.json",dict(registered_at=study.read(runtime)["registered_at"] if runtime.exists() else study.stamp(),
              protocol=study.ref(study.OUT/"protocol.json"),runner=source,
              change="Normalize the Windows temp path and bind the entire eaief namespace to the extracted product. "
                     "The prior attempt ended during origin verification before output commitment or answer release.",
              prior_attempt=study.ref(study.OUT/"attempt-002/failure.json") if (study.OUT/"attempt-002/failure.json").exists() else None))
    if (study.OUT/"result.json").exists():
        return
    if (study.OUT/"committed-output.json").exists():
        study.score()
        return
    if (study.OUT/"answers.json").exists():
        raise ValueError("Answers opened without committed predictions")
    study.release("questions","questions.json")
    name="attempt-"+str(len(list(study.OUT.glob("attempt-*")))+1).zfill(3)
    attempt=study.OUT/name
    attempt.mkdir()
    study.save(name+"/start.json",dict(at=study.stamp(),runtime=study.ref(runtime),candidate=plan["candidate"]))
    try:
        with TemporaryDirectory(prefix="eaief-q06-") as tmp:
            work=Path(tmp).resolve()
            home=work/"package"
            with ZipFile(study.PACKAGE) as bundle:
                for member,pin in json.loads(bundle.read("inventory.json")).items():
                    if not (home/member).resolve().is_relative_to(home) or study.sha256(bundle.read(member)).hexdigest()!=pin:
                        raise ValueError("Product contents outside inventory")
                    bundle.extract(member,home)
            subprocess.run([study.SERVICE,"-I","-B","-X","utf8",__file__,home,work],cwd=study.ROOT,check=True)
            for output in ["native-responses.jsonl.gz","raw/predictions.jsonl.gz","raw/receiver.jsonl.gz",
                           "raw/denials.jsonl.gz","raw/measurement.json"]:
                shutil.copyfile(work/output,attempt/Path(output).name)
    except Exception as error:
        study.save(name+"/failure.json",dict(at=study.stamp(),error=str(error)))
        raise
    study.save("committed-output.json",dict(at=study.stamp(),attempt=name,files={p.name:study.digest(p) for p in sorted(attempt.iterdir())}))
    study.score()


if __name__=="__main__":
    if len(sys.argv)==3:
        home,work=map(Path,sys.argv[1:])
        sys.path.insert(0,str(home/"src"))
        import eaief
        eaief.__path__=[str(home/"src/eaief")]
        study.measure(home,work)
    else:
        run()
