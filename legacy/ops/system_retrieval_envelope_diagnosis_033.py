"""Separate record content from the incidental prompt differences in 033 retrieval pairs."""
from contextlib import closing
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_choice_operations_025 import trial
from verify_system_budget_seal_029 import MODEL
from verify_system_original_quality_025 import load
from verify_system_reuse import read, ref
from verify_system_root_causes_025 import immutable

SOURCE = trial.BASE / "remediation-033/review/overall-gate.json"
AREA = trial.BASE / "remediation-033/envelope-diagnosis"
NOTE = " Use each record only for the facts or scope it establishes."
USER = "<|im_end|>\n<|im_start|>user\n"


def prompts(base, full):
    header, user = full["prompt"].split(USER)
    question, rest = user.split("\nAuthorized records:\nSource text:\n")
    rows, rest = rest.split("\nSource attributes: ")
    attrs, tail = rest.split("\nOptions:\n")
    assert header.endswith(NOTE) and question.startswith("Question:\n")
    assert all(line.startswith("| ") for line in rows.splitlines())
    assert full["options"] == base["options"]
    yield "baseline_original", base["prompt"]
    yield "full_original", full["prompt"]
    for data, order, instruction in product(("data", "empty"), ("rows_first", "question_first"), ("extended", "plain")):
        body = rows if data == "data" else "| No retrieved records."
        records = "Authorized records:\nSource text:\n" + body + "\nSource attributes: " + attrs
        sections = (records, question) if order == "rows_first" else (question, records)
        system = header if instruction == "extended" else header.removesuffix(NOTE)
        yield "_".join((data, order, instruction)), system + USER + "\n".join(sections) + "\nOptions:\n" + tail


def run():
    original = read(SOURCE)
    pairs = {}
    for mode, scores in original["regimes"].items():
        cells = load(scores["evidence"])
        truth = {(r["task"], r["arm"], r["seed"]): r for r in scores["keys"]}
        for k, full in truth.items():
            task, arm, seed = k
            if arm != "D_full":
                continue
            bk = (task, "baseline", seed)
            baseline = truth[bk]
            if full["correct"] == baseline["correct"]:
                continue
            assert cells[k][0] == full["raw"] and cells[bk][0] == baseline["raw"]
            a, b = cells[bk][1], cells[k][1]
            treatments = dict(prompts(a, b))
            assert treatments["data_question_first_extended"] == b["prompt"]
            pairs[mode, task, seed] = (a, b, treatments)
    plan = AREA / "registration.json"
    end = AREA / "end.json"
    raw = AREA / "receiver.sqlite"
    AREA.mkdir(parents=True, exist_ok=True)
    protocol = immutable(plan, dict(registered_at=read(plan)["registered_at"] if plan.exists() else trial.stamp(),
        program=ref(Path(__file__).resolve()), original=ref(SOURCE), model_sha256=original["model_sha256"],
        conditions=list(next(iter(pairs.values()))[2]), keys=sorted(pairs),
        method="Every discordant pair in both budgets. Replay both native anchors, then cross full or empty observation body, question before or after evidence, and with or without the multiline-only instruction. Hold the full record attributes, option order, seed and native controls constant in the factorial cells. Use only for causal diagnosis of these selected pairs."))
    if end.exists():
        assert read(end)["raw"] == ref(raw) and read(end)["registration"] == protocol
        return ref(end)
    sys.path.insert(0, str(trial.ROOT / "tests/context"))
    from native_model import LocalModel
    model = LocalModel(trial.ROOT / ".runtime/verified", trial.TMP / "e3q11-llama", MODEL)
    assert model.weights_sha256 == original["model_sha256"]
    with closing(sqlite3.connect(raw)) as db, model.server() as infer:
        db.execute("CREATE TABLE IF NOT EXISTS cells(mode,task,seed,condition,started,finished,raw BLOB,sha256,PRIMARY KEY(mode,task,seed,condition))")
        for key, (base, full, treatments) in pairs.items():
            for condition, prompt in treatments.items():
                ident = (*key, condition)
                if db.execute("SELECT 1 FROM cells WHERE mode=? AND task=? AND seed=? AND condition=?", ident).fetchone():
                    continue
                tokens = model.tokenize(prompt)
                body = dict(full["receipt"]["body"], prompt=tokens)
                assert len(tokens) + body["n_predict"] <= 1024
                if condition in ("baseline_original", "full_original"):
                    anchor = base if condition == "baseline_original" else full
                    assert body == anchor["receipt"]["body"]
                wire = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                start = trial.stamp()
                response = infer(wire)
                assert response["tokens_evaluated"] == len(tokens) and not response["truncated"]
                blob = json.dumps(dict(prompt=prompt, body=body, response=response, submitted_sha256=sha256(wire).hexdigest()), ensure_ascii=False).encode()
                with db:
                    db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?,?,?)", (*ident, start, trial.stamp(), blob, sha256(blob).hexdigest()))
        assert db.execute("SELECT count(*) FROM cells").fetchone()[0] == 10 * len(pairs)
    return immutable(end, dict(finished=trial.stamp(), registration=protocol, raw=ref(raw)))


if __name__ == "__main__":
    print(run())
