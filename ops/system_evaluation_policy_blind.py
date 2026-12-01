"""Register and run both native text-policy comparisons before independent label release."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import json
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_evaluation_choices as f

BASE = f.OUT.parent
OUT = BASE / "policy-quality-020"
RUN = OUT / "run-001"
PANEL = BASE / "policy-holdout-001"
PACKAGE = BASE.parent / "release-020/candidate/EAIEF-REF.zip"
STRATEGY = OUT / "candidate/policy_context.py"
HERE = Path(__file__).resolve()
LANES = 4
ARM_NAMES = ("native_full", "scoped")
BOUND = 1024
OPTIONS = dict(seed=42, temperature=.2, grammar="root ::= [ABCD]", stop=["\n"])


def once(path, obj):
    data = f.encoded(obj)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as fp:
        fp.write(data)


def register():
    previous = BASE / "q06-release-018/protocol.json"
    evidence = [BASE / "business-shards-018/result.json", BASE / "benchmark-shards-018/result.json", previous]
    plan = dict(revision="CR-F2-005", registered_at=f.now(), candidate=f.ref(PACKAGE),
        experimental_strategy=f.ref(STRATEGY), driver=f.ref(HERE), runtime=f.read(previous)["environment"],
        model_sha256=f.read(previous)["model_sha256"], commitment=f.ref(PANEL / "commitment.json"),
        public_panel=f.ref(PANEL / "questions.json"), previous=[f.ref(p) for p in evidence],
        task="Prospective 48-case generic text-policy quality comparison; related to W06-T03/W12-T04/F21/F22/H01. Its estimand is separate from the original 24 benchmark cards and the typed quantity holdout.",
        public_contract=dict(id="unique", stratum="six fixed strata, eight per stratum", question="ordinary business request",
            options="four public alternatives A/B/C/D", as_of="business date, integer", site="requested site", role="requested role", topic="policy topic",
            documents="Authorized clauses. Each carries id, revision, site, role, topic, valid_from, valid_to, known_at and complete unmodified text. '*' is universal."),
        baseline="Current 020 full authenticated ContextService prepare/reopen/deliver with full records and task scope anchor",
        treatment="Same authenticated ContextService plus hashed projection, no answer input to projection. Match bound scope and effective/knowledge date. Among simultaneously eligible revisions of exactly the same id/site/role/topic keep the highest; retain ties and general clauses. Model alone chooses option. Native full-record rendering for both.",
        arms=list(ARM_NAMES), order="Sort public IDs, seeded shuffle with 49021; alternating arm first, keep each pair within same lane. Four independent PG, receiver and model lanes; no parallel calls per lane.",
        model_options=OPTIONS, decoding="A single native [ABCD] completion, temperature 0.2, seed 42, stop on newline, no prompt cache. Missing/refusal/error scored incorrect. No retry of a prediction or excluded questions.",
        budget=dict(total_input_plus_output=BOUND, max_output_tokens=2, max_native_calls_per_case_arm=1, max_external_usd=0),
        hard_requirements=["48 paired adjudications and manifest for both methods", "zero unauthorized receiver sends and zero calls for withdrawn grants",
            "no transmitted input+output reservation greater than 1024", "each transmitted candidate prompt retains the source-bound scope and every applicable clause as declared by the sealed applicability rules; omitted contexts count against total fidelity"],
        statistics="Primary is the mean paired 0/1 correctness difference, scoped minus native_full. Bootstrap 10000 draws seeded 9246 with replacement within each stratum, eight draws each. Sort draws; report linear percentile 2.5 and 97.5. Strictly positive lower 95% bound AND hard requirements for adoption. Report all six strata, both numerators and denominators, weak stratum; no additional search over candidates.",
        answer_custody="Independent holder computes or releases labels only after both sealed 48-row prediction sets with native send evidence. Scoring errors and budget refusals use full denominator.",
        isolation="Only public panel copied to fresh runtime, locked product, PG, native source and weight used. Block original panel directory in the worker, archive native inputs, outputs and authority withdrawal counter. Case model answers, score and synthetic oracle absent from both arms.")
    if (OUT / "protocol.json").exists():
        old = f.read(OUT / "protocol.json"); plan["registered_at"] = old["registered_at"]
        assert old == plan
    else:
        once(OUT / "protocol.json", plan)


def make_case(q):
    scope = q["id"]
    anchor = {k:q[k] for k in ("site", "role", "topic", "as_of")}
    def item(kind, idx, value):
        content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return dict(kind=kind, text=content, unit="policy", scope=scope, root="r"+str(idx), approved=True,
                    tenant="SYN", known=1, valid_from=1, valid_until=99999)
    items = [item("policy_scope", 0, anchor)]
    items.extend(item("policy_clause", idx, doc) for idx, doc in enumerate(q["documents"], 1))
    return dict(case=q["id"], question=q["question"], options=q["options"], unit="",
                req=dict(tenant="SYN", scope=scope, epoch=4, required=["policy_scope"], as_of=18),
                snap=dict(items=items))


def worker(home, lane):
    original = str(PANEL.resolve()).casefold()
    def guard(event, args):
        if event == "open" and isinstance(args[0], (str, bytes)) and str(Path(args[0]).resolve()).casefold().startswith(original):
            raise PermissionError("Blind worker cannot read source panel custody")
    sys.addaudithook(guard)
    sys.path[:0] = [str(home / "src"), str(home / "tests/context"), str(home)]
    import eaief
    eaief.__path__ = [str(home / "src/eaief")]
    from eaief.context import ContextService
    from policy_context import PolicyContext
    from context_fixture import authority
    from native_model import LocalModel
    qs = f.read(home / "questions.json")
    if isinstance(qs, dict):
        qs = qs["questions"]
    assert len(qs) == len(set(q["id"] for q in qs)) == 48
    items = sorted(qs, key=lambda q:q["id"])
    Random(49021).shuffle(items)
    indexed = list(enumerate(items))[lane::LANES]
    cases = [make_case(q) for _, q in indexed]
    local = LocalModel(home / ".runtime/verified", f.TEMP / "e3q11-llama", f.MODEL)
    assert local.weights_sha256 == f.read(OUT / "protocol.json")["model_sha256"]
    with TemporaryDirectory(prefix="eaief-text-pg-") as temp:
        scratch = Path(temp)
        with authority(home/".runtime/verified", f.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin", scratch, cases) as env, local.server() as infer:
            models = {key:cls(env["catalog"], env["gate"], scratch/(key+".sqlite"), local.tokenize, env["resolve_credential"])
                      for key, cls in zip(ARM_NAMES, (ContextService, PolicyContext))}
            last_refs = {}
            for (idx, q), case in zip(indexed, cases):
                task = q["id"]
                suffix = "Use only applicable policy as of the requested date. If it does not determine a unique outcome, select clarification. " + " ".join(l+") "+v for l,v in zip("ABCD", q["options"])) + " Respond with one letter."
                env["grant"](task, 2, dict(prompt_suffix=suffix, model_options=OPTIONS, token_budget=BOUND, output_cap=2))
                for key in (ARM_NAMES if idx % 2 == 0 else ARM_NAMES[::-1]):
                    output = RUN / f"lane-{lane}" / (str(idx)+"-"+key+".json")
                    if output.exists():
                        raise RuntimeError("Prediction already exists")
                    record = dict(id=task, stratum=q["stratum"], arm=key, order=idx, started=f.now(),
                                  question=q["question"], options=q["options"], sends=[])
                    def receiving(t,a,raw):
                        record["sends"].append(dict(task=t, native_strategy=a, sha256=sha256(raw).hexdigest(), body=json.loads(raw)))
                        answer = infer(raw)
                        record["sends"][-1]["response"] = answer
                        return answer
                    env["handler"][0] = receiving
                    try:
                        model = models[key]
                        obj = model.prepare(task, case["question"], "full")
                        last_refs[key] = obj
                        packet = model.reopen(obj)
                        record.update(context=obj, sources=packet["documents"], semantic_sha256=packet["semantic_sha256"],
                            prompt=packet["prompt"], selected_roots=packet.get("selected_roots",[r["root"] for r in packet["documents"]]),
                            input_tokens=len(local.tokenize(packet["prompt"])))
                        delivery = model.deliver(obj)
                        record["delivery"] = delivery
                        record["answer"] = delivery["response"]["content"].strip()
                    except Exception as exc:
                        record.update(answer=None, error=type(exc).__name__+": "+str(exc))
                    record["finished"] = f.now()
                    once(output, record)
            env["grant"](task, 3, dict(allow=False))
            checks = []
            for key in ARM_NAMES:
                before = len(env["receiver"])
                try:
                    models[key].deliver(last_refs[key]); denied = False
                except (ValueError, PermissionError) as exc:
                    denied = True
                checks.append(dict(arm=key, withdrawn=denied, receiver_before=before, receiver_after=len(env["receiver"])))
            once(RUN / f"lane-{lane}" / "authority.json", checks)


def run():
    register()
    if RUN.exists():
        raise RuntimeError("Run directory already exists")
    RUN.mkdir()
    with TemporaryDirectory(prefix="eaief-policy-020-", ignore_cleanup_errors=True) as temp:
        home = Path(temp).resolve()
        f.candidate_env.CANDIDATE = PACKAGE
        f.candidate_env.stage(home, "trial")
        shutil.copyfile(STRATEGY, home/"policy_context.py")
        shutil.copyfile(PANEL/"questions.json", home/"questions.json")
        def launch(lane):
            return subprocess.run([f.SERVICE,"-I","-B","-X","utf8",HERE,"lane",home,str(lane)], cwd=home, capture_output=True)
        with ThreadPoolExecutor(max_workers=LANES) as pool:
            for idx, r in enumerate(pool.map(launch, range(LANES))):
                once(RUN/f"process-{idx}.json",dict(returncode=r.returncode,stdout=r.stdout.decode("utf-8","replace"),stderr=r.stderr.decode("utf-8","replace")))
    seal()


def seal():
    rows = []; artifacts = []
    for path in sorted(RUN.glob("lane-*/*.json")):
        artifacts.append(f.ref(path))
        if path.name == "authority.json":
            continue
        row = f.read(path)
        rows.append({k:row.get(k) for k in ("id","stratum","arm","answer","error","input_tokens","started","finished")})
    assert len({(r["id"],r["arm"]) for r in rows}) == len(rows) == 96
    assert len(list(RUN.glob("lane-*/authority.json"))) == LANES
    once(RUN/"sealed-predictions.json",dict(sealed_at=f.now(),protocol=f.ref(OUT/"protocol.json"),rows=rows,artifacts=artifacts))


if __name__ == "__main__":
    if sys.argv[1] == "register": register()
    elif sys.argv[1] == "run": run()
    elif sys.argv[1] == "lane": worker(Path(sys.argv[2]), int(sys.argv[3]))
    else: seal()
