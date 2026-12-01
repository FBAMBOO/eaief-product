"""Repeat the registered query and empty-input observations on the packaged 024 build."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_evaluation_gate_query as query
import system_evaluation_gate_a05_retry as empty
from system_dispatch import QUEUE, RUN, encoded, frozen_file, read, ref, stamp

OUT = RUN / "release-024/query-gate/run-001"
GROUPS = {"query": query, "empty": empty}


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    candidate = ref(RUN / "release-024/candidate/EAIEF-REF.zip")
    ledger = read(ref(QUEUE / "current.json"))["ledger"]
    admission = read(ledger)["nodes"]["ENTRY-I-EVALUATION"]
    assert admission["state"] == "AUTO_ADMITTED"
    plans = {label: ref(module.OUT / "protocol.json") for label, module in GROUPS.items()}
    reg = frozen_file(OUT / "protocol.json", encoded(dict(
        registered_at=stamp(), candidate=candidate, ledger=ledger, scope=admission["receipt"],
        plans=plans, workers=[ref(Path(m.__file__)) for m in (*GROUPS.values(), empty.registration)],
        runner=ref(Path(__file__)), criteria="Reuse all six native SQL query checks and the four existing empty/unknown input controls.")))
    codes = {}
    started = stamp()
    with TemporaryDirectory(prefix="eaief-024-query-") as folder:
        home = Path(folder).resolve()
        query.cards.candidate_env.CANDIDATE = query.cards.ROOT / candidate["path"]
        query.cards.candidate_env.stage(home, "trial")
        for label in GROUPS:
            (OUT / label).mkdir()
            proc = subprocess.run([query.cards.SERVICE, "-I", "-B", "-X", "utf8", __file__, label, home],
                                  cwd=home, capture_output=True)
            codes[label] = proc.returncode
            (OUT / label / "run.log").write_bytes(proc.stdout + proc.stderr)
    frozen_file(OUT / "end.json", encoded(dict(registration=reg, candidate=candidate, started_at=started,
        ended_at=stamp(), exit=codes, raw=[ref(p) for p in sorted(OUT.glob("*/*")) if p.is_file()])))
    assert not any(codes.values()), codes


if __name__ == "__main__":
    if len(sys.argv) == 3:
        label, home = sys.argv[1:]
        worker = GROUPS[label]
        worker.OUT = OUT / label
        worker.execute(Path(home))
    else:
        run()
