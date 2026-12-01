"""Replay the original fixed three-choice inputs through the sealed product and native model."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "evidence/system-revision/005"
OLD = BASE / "evaluation/decision-matrix-fixed-024"
OUT = BASE / "remediation-025/quality/fixed"
ZIP = BASE / "release-025/candidate/EAIEF-REF.zip"
TMP = Path(gettempdir())
SERVICE = TMP / "e3q11a/service/python.exe"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def pin(path):
    return {"path": path.relative_to(ROOT).as_posix(), "sha256": sha256(path.read_bytes()).hexdigest()}


def original(index):
    inputs = {}
    for file in sorted(OLD.glob("worker-*.sqlite")):
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for task, arm, seed, blob, h in db.execute("SELECT task,variant,seed,raw,sha256 FROM cells"):
                if sha256((task + "." + arm).encode()).digest()[0] % 3 != index:
                    continue
                assert sha256(blob).hexdigest() == h
                item = json.loads(blob)
                case = task + "." + arm
                opts = item["options"]
                suffix = " " + " ".join(label + ") " + option for label, option in zip("ABC", opts))
                suffix += " Respond with a single letter.<|im_end|>\n<|im_start|>assistant\n"
                lines = item["prompt"]
                assert lines.endswith(suffix) and len(item["evidence"]) == 1
                question = lines[:-len(suffix)].split("\n")[-1]
                source = item["evidence"][0]
                doc = {k: source[k] for k in ("kind", "text", "unit", "scope", "root", "known", "valid_from", "valid_until", "approved")}
                doc["tenant"] = "A"
                case_row = inputs.setdefault(case, dict(case=case, task=task, arm=arm, question=question,
                    unit="choice", options=["A","B","C"], seeds={},
                    req=dict(tenant="A",scope=case,epoch=4,as_of=18,required=["value"]),snap=dict(items=[doc])))
                assert case_row["question"] == question and case_row["snap"]["items"] == [doc] and seed not in case_row["seeds"]
                case_row["seeds"][seed] = (opts, h, item["receipt"]["body"], item["source_pins"], item["operations"], item["source_length"])
    return sorted(inputs.values(), key=lambda c: (c["task"] not in ("T01","T-AC-04","T-AC-09","T-AC-13","T-AC-18"), c["case"]))


def worker(home,index):
    sys.path[:0] = [str(home/"src"),str(home/"tests/context")]
    from context_fixture import authority
    from native_model import LocalModel
    from eaief.context import ContextService
    import eaief.context as releasing
    assert Path(releasing.__file__).resolve().is_relative_to(home)
    inputs = home/".runtime/verified"
    model = LocalModel(inputs,TMP/"e3q11-llama",TMP/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    with closing(sqlite3.connect(OUT/f"worker-{index}.sqlite")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS cells(task,variant,seed,started,finished,raw BLOB,sha256,PRIMARY KEY(task,variant,seed))")
        done = set(db.execute("SELECT task,variant,seed FROM cells"))
        cases = [c for c in original(index) if any((c["task"],c["arm"],s) not in done for s in c["seeds"])]
        if not cases:
            return
        with TemporaryDirectory(prefix="choice025-") as tmp:
            here = Path(tmp)
            with authority(inputs,TMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin",here,cases) as scope, model.server() as infer:
                scope["handler"][0] = lambda task,strategy,body: infer(body)
                service = ContextService(scope["catalog"],scope["gate"],here/"contexts.sqlite",model.tokenize,scope["resolve_credential"])
                for c in cases:
                    for rev, (seed, args) in enumerate(sorted(c["seeds"].items()),2):
                        key = c["task"],c["arm"],seed
                        if key in done:
                            continue
                        options, old, body, source_pins, operations, source_length = args
                        started = stamp()
                        controls = {k: body[k] for k in ("seed","temperature","grammar","stop")}
                        scope["grant"](c["case"],rev,dict(choice_options=options,prompt_suffix="",model_options=controls))
                        handle = service.prepare(c["case"],c["question"],"full")
                        packet = service.reopen(handle)
                        before = len(scope["receiver"])
                        count = len(model.tokenize(packet["prompt"]))
                        delivery = receipt = None
                        if count + body["n_predict"] <= 1024:
                            delivery = service.deliver(handle)
                            receipt = scope["receiver"][-1]
                            assert len(scope["receiver"]) == before + 1 and receipt["sha256"] == delivery["body_sha256"]
                            assert receipt["task"] == c["case"] and delivery["input_tokens"] == count
                        else:
                            try:
                                service.deliver(handle)
                            except ValueError as exc:
                                assert str(exc) == "Context exceeds the authorized token budget"
                            else:
                                raise AssertionError("Authorized input limit not enforced")
                            assert len(scope["receiver"]) == before
                        record = dict(context=handle,prompt=packet["prompt"],evidence=packet["documents"],options=options,
                            source_pins=source_pins,operations=operations,source_length=source_length,receipt=receipt,
                            delivery=delivery,parent_raw_sha256=old,submitted_tokens=count)
                        raw = encode(record)
                        with db:
                            db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?)",(*key,started,stamp(),raw,sha256(raw).hexdigest()))


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    reg = OUT/"protocol.json"
    registration = dict(candidate=pin(ZIP),driver=pin(Path(__file__).resolve()),control=[pin(p) for p in sorted(OLD.glob("worker-*.sqlite"))],
        denominator=1008, allocation="24 x 14 x 3; all original prescribed fixed-input entries; no replacement, new source or new question",
        inputs="Reopen the hashed original receiver envelope, authorized input row, unchanged question, options, model controls and seed. Reconstitute the source and permission in a fresh tenant and use the ordinary ContextService.",
        endpoint="One native Qwen2.5 0.5B via sealed 025, exactly one ABC answer, 1024 input+reserved tokens, two output tokens maximum. Missing, truncated or out-of-budget is incorrect.",
        business="Report bounded quality separately; business passes require their original downstream operation and observed predicate. AC-11 text choices carry no event coverage. Separate T02 model has its own denominator.",
        registered_at=json.loads(reg.read_bytes())["registered_at"] if reg.exists() else stamp())
    assert registration["candidate"]["sha256"] == "fcac1feb4f68ee8625974a989a734fafb898bb02fae1753cb33739cca74c5c56"
    if reg.exists():
        assert json.loads(reg.read_bytes()) == registration
    else:
        with reg.open("xb") as out: out.write(encode(registration))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE = ZIP
    with TemporaryDirectory(prefix="eaief-025-",ignore_cleanup_errors=True) as tmp:
        home = Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        def start(i):
            with (OUT/f"worker-{i}.log").open("ab") as log:
                subprocess.run([SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),home,str(i)],
                               cwd=home,stdout=log,stderr=log,check=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(start,range(3)))


if __name__ == "__main__":
    if len(sys.argv) == 3:
        worker(Path(sys.argv[1]).resolve(),int(sys.argv[2]))
    else:
        run()
