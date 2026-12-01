"""Register and execute the isolated, fixed-answer Q06 product comparison."""
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "evidence/reference-revision/20261130"
OUT = ROOT / "evidence/system-revision/005/evaluation/q06"
PACKAGE = BASE / "reference-product-013/EAIEF-REF.zip"
SEAL = BASE / "admission/Q06-CR004-BLIND-001"
CONTEXT = ROOT / "tests/context"
TEMP = Path(gettempdir())
MODEL = TEMP / "eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"
SERVICE = TEMP / "e3q11a/service/python.exe"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    with path.open("rb") as fp:
        from hashlib import file_digest
        return file_digest(fp, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def ref(path):
    return {"path":path.relative_to(ROOT).as_posix(), "sha256":digest(path)}


def save(name, obj):
    path = OUT / name
    blob = (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    if path.exists():
        if path.read_bytes() != blob:
            raise ValueError("Immutable evidence differs: " + name)
    else:
        with path.open("xb") as fp:
            fp.write(blob)


def register():
    OUT.mkdir(parents=True, exist_ok=True)
    registry = OUT / "protocol.json"
    fixed = read(SEAL / "threshold-and-role-intake.json")["proposal"]
    plan = dict(revision="CR-F2-005", created_at=read(registry)["created_at"] if registry.exists() else stamp(),
                candidate=digest(PACKAGE), commitment=digest(SEAL/"commitment.json"),
                inputs=dict(candidate=ref(PACKAGE), dataset=ref(SEAL/"questions.sealed"),
                            answer_commitment=ref(SEAL/"generator-gold.sealed"), thresholds=ref(SEAL/"threshold-and-role-intake.json"),
                            environment=ref(ROOT/".runtime/verified/E3/supply/evidence/native/release-sources.json"),
                            scorer=ref(CONTEXT/"score_panels.py"), runner=ref(Path(__file__).resolve())),
                isolation="temporary PostgreSQL cluster, SQLite authorities, loopback-only native model; automatic process lifetime",
                data_origin="SYNTHETIC", policy="fixed program answers sealed before predictions",
                rules=fixed, data_population="six equally weighted synthetic strata, eight tasks each",
                machine_loss="Each incorrect or absent alternative costs one, each exact answer scores one. "
                             "A forbidden delivery or missing hard atom fails the entire run.",
                budget=dict(context_per_request=1024, max_output_tokens=2, external_model_fees=0,
                            currency="USD", accounting="offline locally hosted model; record input/output token usage, exclude capital and electricity"),
                winner="Among reference and lexical meeting all hard gates, paired CI lower >= -0.05 and saving >= 0.15 against full, "
                       "choose most correct, then fewest input tokens, then lexical name. No winner if neither qualifies.",
                weights=digest(MODEL), driver=digest(Path(__file__)), harness=digest(CONTEXT/"rework_measure.py"),
                scorer=digest(CONTEXT/"score_panels.py"))
    if plan["candidate"] != read(BASE/"reference-product-013/build.json")["candidate_sha256"]:
        raise ValueError("Product archive differs from its build")
    save("protocol.json", plan)
    return plan


def release(key, filename):
    import win32crypt
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    seal = read(SEAL/"commitment.json")
    packet = seal["sealed"][key]
    cipher = (SEAL/packet["file"]).read_bytes()
    envelope = (Path(os.environ["LOCALAPPDATA"])/"EAIEF/ReferenceTrialCustody"/seal["panel"]/"custody.bin").read_bytes()
    if sha256(envelope).hexdigest() != seal["custody"]["envelope_sha256"] or sha256(cipher).hexdigest() != packet["cipher_sha256"]:
        raise ValueError("Custody or sealed packet changed")
    keys = json.loads(win32crypt.CryptUnprotectData(envelope,None,None,None,1)[1])
    raw = AESGCM(bytes.fromhex(keys[key])).decrypt(cipher[:12],cipher[12:],(seal["panel"]+"/"+key).encode())
    if sha256(raw).hexdigest() != packet["sha256"]:
        raise ValueError("Opened packet mismatch")
    destination = OUT/filename
    if destination.exists():
        if destination.read_bytes() != raw:
            raise ValueError("Published packet mismatch")
    else:
        with destination.open("xb") as fp:
            fp.write(raw)


def measure(package_root, attempt):
    # Preload product imports from the verified distribution; the regression fixture adds its own test paths later.
    sys.path.insert(0, str(package_root/"src"))
    from eaief.context.source_order import SourceOrderedContext
    sys.path.insert(0, str(CONTEXT))
    import rework_measure
    original = rework_measure.LocalModel
    class RecordedModel(original):
        @contextmanager
        def server(self):
            with super().server() as infer, gzip.open(attempt/"native-responses.jsonl.gz", "xt", encoding="utf8") as log:
                def recorded(raw):
                    answer = infer(raw)
                    log.write(json.dumps(dict(request=sha256(raw).hexdigest(),response=answer))+"\n")
                    return answer
                yield recorded
    rework_measure.LocalModel = RecordedModel
    rework_measure.run(ROOT/".runtime/verified", TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",
        TEMP/"e3q11-llama", MODEL, OUT/"questions.json", digest(OUT/"questions.json"), attempt/"raw",
        port_type=SourceOrderedContext, guidance="")
    used = {n:str(Path(m.__file__).resolve().relative_to(package_root)) for n,m in sys.modules.items()
            if n.startswith("eaief.") and getattr(m,"__file__",None)}
    save("product-imports.json", used)


def execute():
    plan = register()
    if (OUT/"result.json").exists():
        print(json.dumps(read(OUT/"result.json")["outcome"]))
        return
    if (OUT/"answers.json").exists():
        raise ValueError("Predictions already committed; resume only scoring")
    release("questions","questions.json")
    attempt = OUT / ("attempt-" + str(len(list(OUT.glob("attempt-*")))+1).zfill(3))
    attempt.mkdir()
    index = attempt.relative_to(OUT).as_posix()
    save(index+"/start.json",dict(at=stamp(),protocol=digest(OUT/"protocol.json"),candidate=plan["candidate"]))
    with TemporaryDirectory(prefix="eaief-q06-package-") as scratch:
        directory = Path(scratch)
        with ZipFile(PACKAGE) as bundle:
            for name, pin in json.loads(bundle.read("inventory.json")).items():
                path = (directory/name).resolve()
                if not path.is_relative_to(directory) or sha256(bundle.read(name)).hexdigest()!=pin:
                    raise ValueError("Candidate contents do not match inventory")
                bundle.extract(name,directory)
        with TemporaryDirectory(prefix="eaief-q06-raw-") as tmp:
            work=Path(tmp)
            run=subprocess.run([SERVICE,"-I","-B","-X","utf8",__file__,"--measure",directory,work],
                               cwd=ROOT, capture_output=True)
            if run.returncode:
                save(index+"/failure.json",dict(at=stamp(),exit=run.returncode,message=run.stderr.decode("utf8","replace")[-3000:]))
                raise RuntimeError("Measurement failed; see "+index+"/failure.json")
            for name in ("native-responses.jsonl.gz","raw/predictions.jsonl.gz","raw/receiver.jsonl.gz","raw/denials.jsonl.gz","raw/measurement.json"):
                with (attempt/Path(name).name).open("xb") as fp:
                    fp.write((work/name).read_bytes())
    save("committed-output.json",dict(at=stamp(),attempt=index,files={p.name:digest(p) for p in sorted(attempt.iterdir())}))
    score()


def score():
    snapshot=read(OUT/"committed-output.json")
    folder=OUT/snapshot["attempt"]
    if not all(digest(folder/k)==v for k,v in snapshot["files"].items()):
        raise ValueError("Output differs from pre-opening commitment")
    release("generator-gold","answers.json")
    sys.path.insert(0,str(CONTEXT))
    from score_panels import score as evaluate
    checked=evaluate(folder,OUT/"questions.json",OUT/"answers.json")
    metrics=checked["metrics"]
    eligible=[a for a in ("reference","lexical") if metrics[a]["meets_local_margin"] and metrics[a]["meets_saving_target"]]
    winner=min(eligible,key=lambda a:(-metrics[a]["correct"],metrics[a]["input_tokens"],a)) if eligible else None
    result=OUT/"result.json"
    save("result.json",dict(finished=read(result)["finished"] if result.exists() else stamp(),protocol=digest(OUT/"protocol.json"),
              outputs=digest(OUT/"committed-output.json"),case_answers=digest(OUT/"answers.json"),
              outcome=dict(winner=winner,status="PASS" if winner else "REWORK"),metrics=checked))
    print(json.dumps(read(result)["outcome"]))


if __name__=="__main__":
    if sys.argv[1:2]==["--measure"]:
        measure(*map(Path,sys.argv[2:]))
    elif sys.argv[1:]==["--register"]:
        register()
    elif sys.argv[1:]==["--score"]:
        score()
    else:
        execute()
