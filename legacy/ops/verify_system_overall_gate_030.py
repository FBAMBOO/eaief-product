"""Recompute both registered task-cluster confidence bounds from sealed 030 native decisions."""
from collections import Counter
from functools import lru_cache
from hashlib import file_digest
import json
from pathlib import Path
from random import Random
import runpy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_system_budget_seal_029 import MODEL, tokenize
from verify_system_original_quality_025 import load, score
from verify_system_observed import connection
from verify_system_reuse import OUT, checked, digest, read, ref
from verify_system_root_causes_025 import immutable

BASE = OUT.parent / "remediation-030"
GATE = BASE / "gate"
ARM = ("D_full", "baseline")
SEEDS = (42, 43, 44)
native_tokens = lru_cache(maxsize=512)(tokenize)


def compare_input(key, row, old_sha, original, enclosing):
    task, arm, seed = key
    assert row["parent_raw_sha256"] == old_sha
    for field in ("evidence", "options", "source_pins", "operations", "source_length"):
        assert row[field] == original[field] == enclosing[field]
    [doc] = row["evidence"]
    assert doc["approved"] and doc["scope"] == task + "." + arm and doc["source_sha256"] == doc["evidence_ref"]["id"]
    if arm == "baseline":
        assert row["source_length"] == 0 and doc["text"] == "No retrieved records." and row["source_pins"] == row["operations"] == []
    else:
        assert row["source_length"] >= len(doc["text"]) and row["source_pins"] and row["operations"][0] == "retrieve:typed-key"
    options = row["options"]
    tail = " " + " ".join(label + ") " + answer for label, answer in zip("ABC", options))
    tail += " Respond with a single letter.<|im_end|>\n<|im_start|>assistant\n"
    assert original["prompt"].endswith(tail)
    question = original["prompt"][:-len(tail)].split("\n")[-1]
    prompt = row["prompt"]
    # The reference renderer previously evaluated all four subsets under the same authorized envelope.
    # Compare the entire message as well as independently parsing the actual question, record and options.
    assert prompt == enclosing["prompt"]
    header, material = prompt.split("<|im_start|>user\nAuthorized records:\n")
    assert header == ("<|im_start|>system\nChoose the one outcome supported by the evidence and the task requirements. "
        "Check the facts, the authority for any action, and the prerequisites for its claimed result. "
        "Treat proposed outcomes as alternatives to assess. Return only the letter of the best answer.<|im_end|>\n")
    record, body = material.split("\nQuestion:\n")
    assert json.loads(record) == {k: doc[k] for k in ("kind", "known", "root", "scope", "text", "unit", "valid_from", "valid_until")}
    actual, offers = body.split("\nOptions:\n")
    assert json.loads(actual) == question
    options_text, post = offers.split("<|im_end|>\n<|im_start|>assistant\n")
    assert post == "The best answer is " and len(options_text.splitlines()) == 3
    for label, line, original_option in zip("ABC", options_text.splitlines(), options):
        assert line.startswith(label + ". ") and json.loads(line[3:]) == original_option
    assert len(native_tokens(prompt)) == row["submitted_tokens"]
    body = row["receipt"]["body"] if row["receipt"] else None
    if body:
        assert body["prompt"] == native_tokens(prompt) and all(body[k] == original["receipt"]["body"][k] for k in ("seed", "temperature", "grammar", "stop", "n_predict", "cache_prompt"))
        response = row["delivery"]["response"]
        assert Path(response["model"]).samefile(MODEL) and response["prompt"] == enclosing["delivery"]["response"]["prompt"]
        assert all(response["generation_settings"][k] == body[k] for k in ("seed", "temperature", "grammar", "stop", "n_predict"))
        assert row["delivery"]["cost_minor_units"] == enclosing["delivery"]["cost_minor_units"] and row["delivery"]["output_cap"] == 2


def regime(mode, files, plan, ended):
    raw_files = files["rows"]
    original_dir = OUT.parent / ("evaluation/decision-matrix-" + mode + "-024")
    protocol = read(original_dir / "protocol.json")
    cost = protocol["cost_ceiling"]
    assert cost == dict(input_plus_output_tokens=1024, output_tokens=2, external_usd=0)
    assert protocol["source_characters"] == (640 if mode == "fixed" else "natural") and protocol["regime"] == mode
    assert "10000 bootstrap repetitions seeded 9246" in protocol["rule"] and "at least -0.05" in protocol["rule"]
    origin = plan["sources"][mode]
    assert origin["parent"] == ref(original_dir / "protocol.json") and all(protocol[k] == value for k, value in origin["frozen_fields"].items())
    prereg = read(checked(protocol["population"]))
    tasks = sorted(prereg["task_ids"])
    assert len(tasks) == 24 and set(SEEDS) == set(prereg["seeds"]) and set(ARM) <= set(prereg["variants"])
    official = {t["id"]: t["expected"] for t in read(checked(protocol["standard"]))["tasks"]}
    gold = read(checked(protocol["preexisting_key"]))
    old_files = read(original_dir / "result.json")["rows"]
    assert origin["control"] == old_files
    old = load(old_files)
    old_review = OUT.parent / "remediation-025/review" / ("original-" + mode + "-recalculation.json")
    matched = load(read(old_review)["databases"])
    cells = load(raw_files)
    assert set(cells) == {(t, a, s) for t in tasks for a in ARM for s in SEEDS}
    records = [r for link in files["sources"] for r in read(checked(link))]
    assert len(records) == 48 and {(r["task"], r["variant"]) for r in records} == {(t, a) for t in tasks for a in ARM}
    packet = runpy.run_path(str(checked(plan["source_builder"])))["packet"]
    public = read(checked(plan["public_metadata"]))
    task_standard = read(checked(protocol["standard"]))["tasks"]
    assert public == {t["id"]: dict(prompt=t["prompt"], domains=t["case_id"] if isinstance(t["case_id"], list) else [t["case_id"]]) for t in task_standard}
    sql = dict.fromkeys(ARM, 0)
    with connection(checked(protocol["synthetic_sources"])) as db:
        for material in records:
            t, arm = material["task"], material["variant"]
            statements = []
            db.set_trace_callback(statements.append)
            fragments, pins, ops = packet(db, t, public[t]["prompt"], public[t]["domains"], arm)
            db.set_trace_callback(None)
            joined = "\n".join(fragments)
            text = (joined[:640] if mode == "fixed" else joined) or "No retrieved records."
            assert bool(statements) == (arm == "D_full") and len(statements) == material["sql_statements"]
            assert all(s.lstrip().lower().startswith("select") for s in statements)
            assert material["source_pins"] == pins and material["operations"] == ops
            assert material["source_length"] == len(joined) and material["delivered_text_sha256"] == digest(text.encode())
            assert all(cells[t, arm, s][1]["evidence"][0]["text"] == text for s in SEEDS)
            sql[arm] += len(statements)
    results, points, workload = [], {}, Counter()
    for key, (raw_sha, item, start, finish) in sorted(cells.items()):
        task, arm, seed = key
        assert plan["registered_at"] <= start <= finish <= ended
        source_sha, original, _, _ = old[key]
        compare_input(key, item, source_sha, original, matched[key][1])
        letter = gold[task][str(seed)]
        assert item["options"]["ABC".index(letter)] == official[task]
        choice, point, inputs, outputs = score(item, key, letter)
        points[key] = int(point)
        workload.update(sent=int(choice is not None), refused=int(choice is None), input_tokens=inputs, output_tokens=outputs)
        results.append(dict(task=task, arm=arm, seed=seed, original_raw=source_sha, raw=raw_sha, expected=letter,
            actual=choice, correct=point, input_tokens=inputs, output_tokens=outputs))
    task_deltas = {t: sum(points[t, "D_full", s] - points[t, "baseline", s] for s in SEEDS) / 3 for t in tasks}
    rng = Random(9246)
    samples = sorted(sum(rng.choices(list(task_deltas.values()), k=24)) / 24 for _ in range(10000))
    lower, upper = samples[249], samples[9749]
    scores = {arm: sum(points[t, arm, s] for t in tasks for s in SEEDS) for arm in ARM}
    return dict(original_protocol=ref(original_dir / "protocol.json"), original_data=old_files, evidence=raw_files,
        previous_envelope=ref(old_review), frozen_answers=protocol["preexisting_key"], source_characters=protocol["source_characters"],
        model_sha256=protocol["model_sha256"], arm_scores=scores, per_arm=72, task_deltas=task_deltas,
        paired_accuracy_difference=(scores["D_full"] - scores["baseline"]) / 72, paired_ci95=[lower, upper],
        superior=lower > 0, noninferior=lower >= -0.05, native=workload, source_statements=sql, source_receipts=files["sources"], keys=results)


def verify():
    end_ref = ref(GATE / "end.json")
    end = read(checked(end_ref))
    plan = read(checked(end["registration"]))
    for k in ("driver", "native_driver", "candidate", "source_builder", "public_metadata"):
        checked(plan[k])
    assert plan["candidate"] == end["candidate"] and end["candidate"]["sha256"] == "23aa17fb3e0b97e3747305a770c3368cd4287c39323e17514f94210cf82bd501"
    assert plan["seeds"] == list(SEEDS) and set(plan["arms"]) == set(ARM) and plan["per_regime"] == 144 and plan["denominator"] == 288
    with MODEL.open("rb") as f:
        model = file_digest(f, "sha256").hexdigest()
    by_mode = {mode: regime(mode, end["regimes"][mode], plan, end["finished"]) for mode in ("fixed", "free")}
    assert all(r["model_sha256"] == model for r in by_mode.values())
    return immutable(BASE / "review/overall-gate.json", dict(program=ref(Path(__file__).resolve()), candidate=plan["candidate"],
        registration=end["registration"], sealed=end_ref, registered_at=plan["registered_at"], completed_at=end["finished"],
        model_sha256=model, margin=-0.05, regimes=by_mode, all_noninferior=all(r["noninferior"] for r in by_mode.values()),
        rule="Lower bound of the preregistered 95 percent task-cluster interval must be at least -0.05 in each budget regime. Missing or truncated decisions score zero. Explicit native operations and blind results are scored separately."))


if __name__ == "__main__":
    print(verify())
