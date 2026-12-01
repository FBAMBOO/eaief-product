"""Run 025 choices through the original business operations, with their original oracles."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT, BASE, SERVICE, now, read, ref, save
import system_evaluation_cell_runner as cells

OUT = BASE / "remediation-025/quality/workflows"
PANEL = OUT.parent / "fixed"
ZIP = BASE / "release-025/candidate/EAIEF-REF.zip"
OLD = BASE / "evaluation"
HERE = Path(__file__).resolve()
PRIOR = dict(gate="hard-conditional-shards-024", budget="budget-shards-024", context="context-native-024",
             host="host-native-024", replica="replica-workflow-024", scoring="B24-workflow-024",
             knowledge="knowledge-workflow-024", engineering="engineering-workflow-024/recovery-002",
             resource="resource-workflow-024", policy="policy-native-024", orders="../actions/current-024")


def panel():
    proofs = [ref(p) for p in sorted(PANEL.glob("worker-*.sqlite"))]
    keys = set()
    for proof in proofs:
        path = ROOT / proof["path"]
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            for task, variant, seed in db.execute("select task,variant,seed from cells"):
                assert (task, variant, seed) not in keys
                keys.add((task, variant, seed))
    assert len(keys) == 1008 and len(proofs) == 3
    manifest = dict(protocol=ref(PANEL / "protocol.json"), measurements=len(keys), rows=proofs)
    path = PANEL / "result.json"
    if path.exists():
        assert read(path) == manifest
    else:
        save(path, manifest)


def register(group):
    folder = OUT / group
    folder.mkdir(exist_ok=True, parents=True)
    old = (OLD / PRIOR[group] / ("registration.json" if group == "orders" else "protocol.json")).resolve()
    rule = read(old)
    path = folder / "protocol.json"
    doc = dict(candidate=ref(ZIP), parent_protocol=ref(old), registered_at=read(path)["registered_at"] if path.exists() else now(),
               runner=ref(HERE), matrix_protocol=ref(PANEL / "protocol.json"), data_origin="SYNTHETIC", group=group,
               criterion="Execute original native operations with current build and original source/option semantics. Preserve all initial failures, missed prerequisites and guard outcomes.")
    for k in ["routes", "options", "rule", "option_operations", "criteria", "procedures", "expected"]:
        if k in rule:
            doc[k] = rule[k]
    if group in ("context", "host"):
        doc["routes"] = {rule["case"]: rule["rule"]["routes"]}
    if path.exists():
        assert read(path) == doc
    else:
        save(path, doc)


def worker(group, home, folder, validator):
    import system_evaluation_choices as fixed
    import system_evaluation_workflows_016 as flows
    fixed.OUT = PANEL
    cells.study.folder = lambda mode: PANEL
    flows.folder = lambda _: folder
    flows.DECISIONS = PANEL
    if group == "policy":
        import system_evaluation_advice as policy
        policy.OUT = folder
        policy.execute(home)
        return
    parts = read(PANEL / "result.json")["rows"]
    if group == "engineering":
        import system_engineering_cells as eng
        eng.PANEL = PANEL
        jobs = folder / "model-inputs.json"
        save(jobs, eng.inputs())
        work = folder / "engine"
        work.mkdir()
        (work / jobs.name).write_bytes(jobs.read_bytes())
        save(work / "protocol.json", dict(parent=ref(folder / "protocol.json"), model_inputs=ref(jobs), routes=eng.ROUTES, execution_candidate=ref(ZIP)))
        eng.work(home, work, home.parent, validator)
    elif group == "resource":
        flows.resource.OUT = folder
        flows.bind(group)
        for batch in range(7):
            flows.resource.execute(home, batch)
    elif group == "knowledge":
        flows.knowledge.OUT = folder
        flows.knowledge.execute(home)
    elif group == "scoring":
        import system_evaluation_b24 as scoring
        scoring.OUT = folder
        scoring.execute(home)
    elif group == "gate":
        import system_evaluation_gate_shards as gates
        gates.OUT = folder
        for lane in range(len(parts)):
            gates.operate(home, lane)
    elif group in ("budget", "context"):
        import system_evaluation_budget_context_shards as context
        context.OUT = folder
        for lane in range(len(parts)):
            context.operate(home, lane)
    else:
        import system_evaluation_host_replica_shards as hosts
        sys.path[:0] = [str(home), str(home / "src"), str(home / "tests/knowledge")]
        import eaief
        eaief.__path__ = [str(home / "src/eaief")]
        hosts.OUT = folder
        rows = [r for lane in range(len(parts)) for r in cells.source_rows(folder, lane)]
        if group == "host":
            hosts.host_cells(home, rows)
        elif group == "replica":
            for row in rows:
                hosts.replica(home, row)
        else:
            raise ValueError(group)


def orders(folder):
    import system_action_trial as actions
    import system_transfer_t05 as transfer
    initial = read(folder / "protocol.json")
    path = folder / "registration.json"
    data = dict(initial, dataset=ref(PANEL / "protocol.json"))
    if not path.exists():
        save(path, data)
    assert read(path) == data
    actions.OUT, actions.MATRIX = folder, PANEL
    actions.register = lambda: data
    actions.run()
    transfer.run()


def run(group):
    base = OUT / group
    register(group)
    if list(base.glob("attempt-*/execution.json")):
        return
    folder = base / ("attempt-%03d" % (len(list(base.glob("attempt-*"))) + 1))
    folder.mkdir()
    (folder / "protocol.json").write_bytes((base / "protocol.json").read_bytes())
    bindings = [] if group == "policy" else [ref(PANEL / "result.json")]
    start = now()
    try:
        if group == "orders":
            orders(folder)
        else:
            from system_evaluation_choices import candidate_env
            candidate_env.CANDIDATE = ZIP
            with TemporaryDirectory(prefix="eaief-native025-", ignore_cleanup_errors=True) as tmp:
                home = Path(tmp).resolve() / "app"
                home.mkdir()
                candidate_env.stage(home, "T04" if group == "resource" else "trial")
                proc = subprocess.run([SERVICE, "-I", "-B", "-X", "utf8", HERE, "child", group, home, folder, sys.executable],
                                      cwd=home, capture_output=True)
                (folder / "worker.log").write_bytes(proc.stdout + proc.stderr)
                if proc.returncode:
                    raise RuntimeError(proc.stderr.decode("utf8", errors="replace")[-1200:])
        files = [ref(p) for p in sorted(folder.rglob("*")) if p.is_file() and p.name != ".lock"]
        save(folder / "execution.json", dict(candidate=ref(ZIP), registration=ref(base / "protocol.json"),
            model_inputs=bindings, started_at=start, ended_at=now(), raw=files))
    except Exception as exc:
        save(folder / "failure.json", dict(candidate=ref(ZIP), started_at=start, ended_at=now(), error=str(exc)))
        raise


if __name__ == "__main__":
    if sys.argv[1] == "register":
        for name in PRIOR:
            register(name)
    elif sys.argv[1] == "panel":
        panel()
    elif sys.argv[1] == "child":
        worker(sys.argv[2], *map(Path, sys.argv[3:]))
    else:
        run(sys.argv[1])
