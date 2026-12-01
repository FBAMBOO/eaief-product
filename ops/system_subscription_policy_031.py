"""Measure policy checks inside the sealed ordinary subscriber without replacing any product calls."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import system_subscription_withdrawal_031 as delivery
from system_source_acceptance import now, read, ref, save

AREA = delivery.BASE / "remediation-031/subscription-policy"
MEMBER = "adapters/engineering/__init__.py"
MARKERS = {
    "subject": "with self.planner.contexts.catalog.registry._session()",
    "lookup": "with closing(sqlite3.connect(self.authority.as_uri()",
    "publisher": "with closing(sqlite3.connect(self.ledger.as_uri()",
    "permission_denied": 'raise PermissionError("No active report subscription")',
    "revalidate": "latest=db.execute(",
    "release_data": 'row=db.execute("SELECT c.seq,',
    "window": "when=self.clock()",
    "inbox_insert": 'db.execute("INSERT INTO inbox.report_delivery ',
}


def source_pin():
    with ZipFile(delivery.PACKAGE) as archive:
        raw = archive.read(MEMBER)
    rows = raw.decode("utf8").splitlines()
    method = next(i for i, row in enumerate(rows) if row.startswith("    def deliver_subscription("))
    markers = {}
    for key, prefix in MARKERS.items():
        [line] = [i for i, row in enumerate(rows[method:], method + 1) if row.strip().startswith(prefix)]
        markers[key] = line
    return dict(member=MEMBER, sha256=sha256(raw).hexdigest(), markers=markers)


def observed_worker(home, validator, folder):
    source = (home/MEMBER).resolve()
    spec = read(folder/"protocol.json")
    assert sha256(source.read_bytes()).hexdigest() == spec["source"]["sha256"]
    current = None
    with (folder/"policy-events.jsonl").open("x", encoding="utf8") as stream:
        def subscriber(frame, event, arg):
            nonlocal current
            stamp = perf_counter_ns()
            current["events"].append([event, frame.f_lineno, stamp])
            if event == "return":
                stream.write(json.dumps(current, separators=(",", ":")) + "\n")
                current = None
            return subscriber

        def trace(frame, event, arg):
            nonlocal current
            name = frame.f_code.co_name
            if event != "call" or name not in ("deliver_subscription", "_access") or Path(frame.f_code.co_filename) != source:
                return None
            if name == "deliver_subscription":
                assert current is None
                current = dict(subscription=frame.f_locals["subscription"], watermark=frame.f_locals["watermark"], events=[], team_reads=[])
                subscriber(frame, event, arg)
                return subscriber
            if current is not None and frame.f_locals["method"] == "read":
                interval = [perf_counter_ns()]
                current["team_reads"].append(interval)
                frame.f_trace_lines = False
                def stop(frame, event, arg):
                    if event == "return":
                        interval.append(perf_counter_ns())
                    return stop
                return stop
            return None

        sys.settrace(trace)
        try:
            delivery.worker(home, validator, folder)
        finally:
            sys.settrace(None)


def run():
    from system_subscription_withdrawal_031 import trial
    previous = sorted(AREA.glob("attempt-*/end.json"))
    if previous and read(previous[-1])["code"] == 0:
        print(ref(previous[-1]))
        return
    folder = AREA/("attempt-%03d" % (len(list(AREA.glob("attempt-*"))) + 1))
    folder.mkdir(parents=True)
    reg = folder/"protocol.json"
    assert ref(delivery.PACKAGE)["sha256"] == "23aa17fb3e0b97e3747305a770c3368cd4287c39323e17514f94210cf82bd501"
    save(reg, dict(candidate=ref(delivery.PACKAGE), driver=ref(Path(__file__).resolve()), source=source_pin(),
         delivery_driver=ref(Path(delivery.__file__).resolve()), registered_at=now(), prior=[ref(p) for p in previous],
         standard=ref(trial.ROOT/"baseline-revisions/CR-F2-005/dispatch/dag.json"), node="CHECK-P02", criteria=["P02.2","P02.5"],
         dataset="SYNTHETIC", phases=list(delivery.PHASES), subscriptions=["batch-%03d" % i for i in range(100)], control="control",
         latency_rule=dict(clock="perf_counter_ns", p95="nearest rank per phase, no discards or warm-up", max_ns=50_000_000,
             samples_per_phase=100, control_in_p95=False, adjustment_ns=0,
             intervals=["two complete source team read checks", "subject through grant lookup to publisher open or denial exception",
                        "transactional grant and inbox identity revalidation to release-data query",
                        "final window and quota to first receiver insertion or transaction cleanup for replay"],
             scope="Owner-local report team and subscription checks. Includes actual identity resolution within these checks. Excludes planner validation, file delivery/commit and content verification. No deductions for observation overhead."),
         audit_rule="For each refusal require a source-owned durable decision with subscription ID, denied result and time. Compare source/publisher/receiver schemas and contents, sealed executed branch and caller observation. Caller outcomes do not qualify as source audit."))
    sys.path.insert(0, str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE = delivery.PACKAGE
    started = now()
    with TemporaryDirectory(prefix="ea-policy031-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp).resolve()
        candidate_env.stage(home, "trial")
        proc = subprocess.run([trial.SERVICE, "-I", "-B", "-X", "utf8", Path(__file__).resolve(),
                               "worker", home, sys.executable, folder], cwd=trial.TMP.resolve(), capture_output=True, timeout=1500)
        (folder/"process.log").write_bytes(proc.stdout + proc.stderr)
    save(folder/"end.json", dict(registration=ref(reg), candidate=ref(delivery.PACKAGE), started_at=started,
         ended_at=now(), code=proc.returncode, raw=[ref(p) for p in sorted(folder.rglob("*")) if p.is_file() and p != reg]))
    proc.check_returncode()
    print(ref(folder/"end.json"))


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        observed_worker(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
    else:
        run()
