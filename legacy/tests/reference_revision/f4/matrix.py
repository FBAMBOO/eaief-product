"""Pair each fresh reference-product control with its actual registered advisory arm and seed."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import perf_counter
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT / "evidence/isolated-development/20261130"
OUT = ROOT / "evidence/revised-generic/20261130/f4"
INPUTS = ROOT / ".runtime/verified"
SERVICE = Path(gettempdir()) / "e3q11a/service/python.exe"
SCENARIOS = ROOT / "tests/system/acceptance/synthetic"
spec = json.loads((INPUTS / "F11/tests/benchmark_manifest.example.json").read_bytes())
profiles = list(product(spec["variants"], spec["seeds"]))
TEMP = Path(gettempdir())
PANEL = {
    "catalog": (SCENARIOS / "catalog_revisions.py", (3, 4), []),
    "gates": (SCENARIOS / "gate_context.py", (5, 6, 7, 8), []),
    "knowledge": (SCENARIOS / "knowledge_controls.py", (11, 15, 16), [INPUTS]),
    "trace": (SCENARIOS / "claim_trace.py", (17,), []),
    "score": (ROOT / "tests/observability/product_ledger.py", (18,), [INPUTS]),
    "source": (SCENARIOS / "source_lifecycle.py", (2,), []),
    "handoff": (ROOT / "tests/agent/control_modes.py", (14,), [INPUTS, TEMP / "eaief-dev-51fad9a6/core-pg/pgsql/bin",
                TEMP / "e3q11-llama", TEMP / "eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf"]),
    "actions": (Path(__file__).with_name("business.py"), (10, 12, 13), []),
}
MISSING = [i for i in range(2, 19) if i != 9]


def now():
    return datetime.now(timezone.utc).isoformat()


def pin(raw):
    return sha256(raw).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(value, fp, ensure_ascii=False, indent=2, allow_nan=False)
        fp.write("\n")


def register():
    sys.path.insert(0, str(ROOT / "tests/benchmark/synthesis"))
    from sim_sources import packet
    dataset = (INPUTS / "F11/input_v1/benchmark/dataset.json").read_bytes()
    tasks = {r["id"]: r for r in json.loads(dataset)["tasks"]}
    folder = ARCHIVE / "matrix-concise"
    recorded = json.loads((folder / "registration.json").read_bytes())
    inputs = folder / "sources.sqlite"
    assert pin(dataset) == spec["dataset_sha256"] == recorded["dataset"]
    assert pin(inputs.read_bytes()) == recorded["source_snapshot"]
    rows = []
    def db(path):
        return closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True))
    with db(inputs) as sources, db(folder / "observations.sqlite") as cells:
        for n, (arm, seed) in product(MISSING, profiles):
            name = f"T-AC-{n:02}"
            item = tasks[name]
            text, sources_used, operations = packet(sources, name, item["prompt"], item["case_id"], arm)
            req, resp, obs = cells.execute("SELECT request,response,observation FROM cells WHERE task=? AND variant=? AND seed=?",
                                          (name, arm, seed)).fetchone()
            obs = json.loads(obs)
            assert obs["request_sha256"] == pin(req) and obs["response_sha256"] == pin(resp)
            assert (sources_used, operations) == (obs["source_pins"], obs["operations"])
            assert json.loads(req)["seed"] == seed
            rows.append(dict(task=name, arm=arm, seed=seed, request_sha256=pin(req), response_sha256=pin(resp),
                             arm_packet_sha256=pin(json.dumps(text, ensure_ascii=False).encode()), operations=operations))
    write(OUT / "trial-design.json", dict(registered_at=now(), candidate=pin((ARCHIVE / "product-candidate/EAIEF-SIM.zip").read_bytes()),
          matrix_profile=recorded["profile"], model=recorded["model"], dataset_sha256=pin(dataset),
          sources_sha256=recorded["source_snapshot"], keys=rows, kind="disclosed deterministic regression",
          measurement="The historical inference used the corresponding advisory ablation. This trial adds a new product control for each missing key; authorization and deterministic controls remain enabled in every arm.",
          business_labels=None, formal_budget=None, full_security_evaluation=None))


def panel(group, arm, seed):
    program, ids, args = PANEL[group]
    out = OUT / "runs" / group / f"{arm}-{seed}.zip"
    if out.is_file():
        with ZipFile(out) as z:
            assert not z.testzip() and json.loads(z.read("receipt.json"))["status"] == "passed"
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    argv = [str(SERVICE), "-I", "-B", "-X", "utf8", str(program)]
    start = now()
    timer = perf_counter()
    with TemporaryDirectory(prefix="eaief-ref-control-") as work:
        target = Path(work) / "output"
        cell_args = [arm, str(seed)] if group == "actions" else []
        run = subprocess.run([*argv, *map(str,args), *cell_args, str(target)], cwd=ROOT, capture_output=True, timeout=600)
        if run.returncode:
            reason = run.stderr.decode("utf8", "replace")[-2000:]
            failure = out.with_suffix("." + pin(reason.encode())[:16] + ".failure.json")
            if not failure.exists():
                write(failure, dict(time=now(), code=run.returncode, message=reason))
            raise RuntimeError(f"Control failed: {group}, {arm}, {seed}")
        native = {f.name: f.read_bytes() for f in target.glob("*.json") if f.name != "manifest.json"}
        checked = json.loads(native["checks.json"])
        counts = {f"T-AC-{i:02}": sum(r["case"].startswith(f"T-AC{i:02}-") for r in checked) for i in ids}
        if group in ("score", "handoff"):
            counts = {f"T-AC-{ids[0]:02}": len(checked)}
        assert all(counts.values()) and all(r["passed"] is True for r in checked)
        receipt = dict(status="passed", arm=arm, seed=seed, checks=counts, started=start, finished=now(),
                       elapsed_s=perf_counter()-timer, script=program.relative_to(ROOT).as_posix(),
                       script_sha256=pin(program.read_bytes()), raw={k:pin(v) for k,v in native.items()})
        pending = out.with_suffix(".building")
        with ZipFile(pending, "w", compression=ZIP_DEFLATED) as z:
            for name, raw in sorted(native.items()):
                z.writestr(name, raw)
            z.writestr("receipt.json", json.dumps(receipt, ensure_ascii=False).encode())
        pending.replace(out)


if __name__ == "__main__":
    group = sys.argv[1]
    if group == "register":
        register()
    else:
        assert (OUT / "trial-design.json").is_file()
        with ThreadPoolExecutor(max_workers=int(sys.argv[2])) as workers:
            for job in [workers.submit(panel, group, a, s) for a, s in profiles]:
                job.result()
        print(group, len(profiles), "native arm/seed runs")
