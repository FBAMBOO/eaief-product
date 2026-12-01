"""Run the H01 technical protocol on newly sealed synthetic cases. Business ratings stay unfilled."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT=Path(__file__).resolve().parents[3]
BLIND=ROOT/"evidence/W06-T03/independent-core-blind-004/seal.py"
MEASURE=ROOT/"tests/context/rework_measure.py"
SCORE=ROOT/"tests/context/score_panels.py"

def now():
    return datetime.now(timezone.utc).isoformat()

def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()

def write(path,obj):
    with path.open("x",encoding="utf8") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.write("\n")

def open_packet(work,private,key,expected,destination):
    sealed=(work/(key+".enc")).read_bytes()
    if sha256(sealed).hexdigest()!=expected["encrypted_sha256"]:
        raise ValueError("Sealed packet digest mismatch")
    raw=AESGCM((private/(key+".key")).read_bytes()).decrypt(sealed[:12],sealed[12:],key.encode())
    if sha256(raw).hexdigest()!=expected["sha256"]:
        raise ValueError("Released packet digest mismatch")
    with destination.open("xb") as f:f.write(raw)

def run(out,source_order=False):
    out.mkdir(parents=True,exist_ok=False)
    tmp=Path(gettempdir())
    # Restricted test data and source databases are built outside retained evidence.
    with TemporaryDirectory(prefix="eaief-h01-dev-",ignore_cleanup_errors=True) as scratch:
        work=Path(scratch); keys=work/"keycustody"
        runpy.run_path(str(BLIND))["run"](work,keys)
        commitment=json.loads((work/"commitment.json").read_bytes())
        commitment.update(custodian="synthetic-harness (single operator)",scope="synthetic technical rehearsal",
                          benchmark="scoped register lookup, three native context paths",
                          measurements_sha256=fingerprint(MEASURE),scorer_sha256=fingerprint(SCORE),
                          generator_sha256=fingerprint(BLIND),model_sha256=fingerprint(tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"),
                          source_order=source_order,source_order_sha256=(fingerprint(ROOT/"src/eaief/context/source_order.py") if source_order else None),
                          business_raters=[],authority="single-machine randomized fixture, no human or enterprise attestation")
        write(out/"commitment.json",commitment)
        inputs=out/"released-inputs.json"
        open_packet(work,keys,"inputs",commitment["files"]["inputs"],inputs)
        measure_panel(out,work,keys,work/"measure",commitment)


def measure_panel(out,work,keys,measure_dir,commitment):
    tmp=Path(gettempdir())
    inputs=out/"released-inputs.json"
    source_order=commitment.get("source_order",False)
    if fingerprint(inputs)!=commitment["files"]["inputs"]["sha256"] or fingerprint(MEASURE)!=commitment["measurements_sha256"]:
        raise ValueError("Corpus or runner no longer matches the preregistration")
    if source_order and fingerprint(ROOT/"src/eaief/context/source_order.py")!=commitment["source_order_sha256"]:
        raise ValueError("Changed source-order candidate")
    args=[sys.executable,"-I","-B","-X","utf8",MEASURE,ROOT/".runtime/verified",
          tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",tmp/"e3q11-llama",
          tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf",inputs,
          commitment["files"]["inputs"]["sha256"],measure_dir]
    if source_order:
        args[5:6]=[Path(__file__).resolve(),"--measure-source-order"]
    subprocess.run(args,cwd=ROOT,check=True)
    for name in ("predictions.jsonl.gz","receiver.jsonl.gz","denials.jsonl.gz","measurement.json"):
        (out/name).write_bytes((measure_dir/name).read_bytes())
    write(out/"outputs-before-labels.json",dict(at=now(),predictions_sha256=fingerprint(out/"predictions.jsonl.gz"),
                receipt_sha256=fingerprint(out/"receiver.jsonl.gz"),commitment_sha256=fingerprint(out/"commitment.json")))
    gold=out/"opened-labels.json"
    open_packet(work,keys,"labels",commitment["files"]["labels"],gold)
    metrics=runpy.run_path(str(SCORE))["score"](out,inputs,gold)
    values=json.loads(inputs.read_bytes())
    raw={c["case"] for c in values}
    comparison={}
    for k in range(1,5):
        prior=ROOT/f"evidence/W06-T03/independent-core-blind-{k:03}/released-inputs.json"
        prior_ids={c["case"] for c in json.loads(prior.read_bytes())}
        comparison[str(k)]=len(raw & prior_ids)
    for prior_file in out.parent.glob("synthetic-*/released-inputs.json"):
        if prior_file.parent!=out:
            comparison[prior_file.parent.name]=len(raw & {c["case"] for c in json.loads(prior_file.read_bytes())})
    metrics.update(scored=now(),previous_holdout_case_id_overlap=comparison,case_id_count=len(raw),
                   formal_score=None,eligible_raters=[],business_adjudication=None,
                   external_requirements=["approved Q06 domain, losses, sample size, margin and budget",
                                          "authorized enterprise holdout and custody with documented provenance",
                                          "two independent named business raters and disagreement adjudicator"])
    write(out/"score.json",metrics)
    print(metrics["measurements"],metrics["metrics"]["reference"],flush=True)
if __name__=="__main__":
    if sys.argv[1]=="--replay-opened":
        original,out=(Path(v).resolve() for v in sys.argv[2:])
        base=json.loads((original/"commitment.json").read_bytes())
        raw=original/"released-inputs.json"
        if fingerprint(raw)!=base["files"]["inputs"]["sha256"]:raise ValueError("Original panel changed")
        out.mkdir(parents=True,exist_ok=False);tmp=Path(gettempdir())
        register=dict(at=now(),type="opened-panel technical regression; labels already public",
                      prior_commitment=fingerprint(original/"commitment.json"),source_order=fingerprint(ROOT/"src/eaief/context/source_order.py"),
                      input_sha256=fingerprint(raw),scorer=fingerprint(SCORE),runner=fingerprint(MEASURE))
        write(out/"protocol.json",register)
        with TemporaryDirectory(prefix="eaief-h01-regression-",ignore_cleanup_errors=True) as directory:
            measured=Path(directory)/"measure"
            subprocess.run([sys.executable,"-I","-B","-X","utf8",Path(__file__).resolve(),"--measure-source-order",
                            ROOT/".runtime/verified",tmp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",tmp/"e3q11-llama",
                            tmp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf",raw,fingerprint(raw),measured],check=True,cwd=ROOT)
            for name in ("predictions.jsonl.gz","receiver.jsonl.gz","denials.jsonl.gz","measurement.json"):
                (out/name).write_bytes((measured/name).read_bytes())
            values=runpy.run_path(str(SCORE))["score"](out,raw,original/"opened-labels.json")
            values.update(type=register["type"],formal_score=None)
            write(out/"score.json",values);print(values["metrics"]["reference"])
    elif sys.argv[1]=="--resume-sealed":
        out,work,measure_dir=(Path(v).resolve() for v in sys.argv[2:])
        commitment=json.loads((out/"commitment.json").read_bytes())
        if json.loads((work/"commitment.json").read_bytes())["files"]!=commitment["files"] or (out/"opened-labels.json").exists():
            raise ValueError("No matching unopened seal")
        write(out/("resume-"+measure_dir.name+".json"),dict(at=now(),reason="Execution host reset before a complete panel was published",
              commitment_sha256=fingerprint(out/"commitment.json"),model_sha256=commitment["model_sha256"]))
        measure_panel(out,work,work/"keycustody",measure_dir,commitment)
    elif sys.argv[1]=="--measure-source-order":
        sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context")]
        from eaief.context.source_order import SourceOrderedContext
        from rework_measure import run as measure
        measure(*(Path(x).resolve() for x in sys.argv[2:7]),sys.argv[7],Path(sys.argv[8]).resolve(),port_type=SourceOrderedContext,guidance="")
    else:
        run(Path(sys.argv[1]).resolve(),"--source-order" in sys.argv[2:])
