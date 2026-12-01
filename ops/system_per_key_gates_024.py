"""Replay B11–13 against the actual model requests and native product of release 024."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_evaluation_gate_shards as gates
import system_evaluation_budget_context_shards as budget
import system_matrix_retest_024 as matrix
from reference_dispatch import ref, read
from system_dispatch import encoded, frozen_file, stamp

GROUPS = {"hard-conditional": (gates, gates.TS), "budget": (budget, ("T-AC-07",))}


def folder(group):
    return matrix.ROOT / (group + "-shards-024")


def run(group):
    worker, tasks = GROUPS[group]
    out = folder(group)
    out.mkdir(exist_ok=True)
    if (out / "result.json").exists():
        result = read(ref(out / "result.json"))
        assert result["candidate"] == ref(matrix.PKG)
        for row in result["rows"]:
            read(row["raw"])
        return
    plan = ref(worker.OUT / "protocol.json")
    previous = read(plan)
    source = ref(matrix.folder("fixed") / "result.json")
    prereg = out / "protocol.json"
    protocol = frozen_file(prereg, encoded(dict(previous,
        registered_at=read(ref(prereg))["registered_at"] if prereg.exists() else stamp(),
        source=source, candidate=ref(matrix.PKG), driver=ref(Path(__file__)),
        original=plan, executor=ref(Path(worker.__file__)), routes={k: previous["routes"][k] for k in tasks})))
    with TemporaryDirectory(prefix="eaief-024-keygate-") as tmp:
        home = Path(tmp).resolve()
        matrix.f.candidate_env.CANDIDATE = matrix.PKG
        matrix.f.candidate_env.stage(home, "trial")

        def lane(number):
            start = stamp()
            proc = subprocess.run([matrix.f.SERVICE, "-I", "-B", "-X", "utf8", __file__, group, str(number), home],
                                  cwd=home, capture_output=True)
            return frozen_file(out / ("lane-" + str(number) + "-" + start.replace(":", "-") + ".json"),
                               encoded(dict(registration=protocol, started_at=start, ended_at=stamp(),
                                            exit=proc.returncode, log=(proc.stdout+proc.stderr).decode("utf8", "replace"))))

        with ThreadPoolExecutor(2) as workers:
            windows = list(workers.map(lane, range(4)))
    assert all(read(p)["exit"] == 0 for p in windows), windows
    rows = []
    for path in sorted(out.glob("*.json")):
        if len(path.stem) == 64:
            pin = ref(path)
            row = read(pin)
            rows.append({k: row[k] for k in ("task", "variant", "seed", "model_pin", "control", "joint")} | {"raw": pin})
    assert len(rows) == len({(r["task"], r["variant"], r["seed"]) for r in rows}) == 42 * len(tasks)
    totals = {k: {name: sum(r[name] for r in rows if r["task"] == k) for name in ("control", "joint")} for k in tasks}
    frozen_file(out / "result.json", encoded(dict(candidate=ref(matrix.PKG), protocol=protocol, windows=windows,
                                                  rows=rows, results=totals)))


if __name__ == "__main__":
    group = sys.argv[1]
    if len(sys.argv) == 4:
        module = GROUPS[group][0]
        module.study.folder = matrix.folder
        module.OUT = folder(group)
        module.operate(Path(sys.argv[3]), int(sys.argv[2]))
    else:
        run(group)
