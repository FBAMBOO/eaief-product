"""Time one normal reference grant decision and revocation propagation over 30 separate source commits."""
from datetime import datetime, timezone
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pilot import ROOT, SNAPSHOT, digest, save


def run(directory, target):
    sys.path.insert(0, str(ROOT / "integrations/20261130/analysis-workspace"))
    import analysis
    source = ROOT / "integrations/20261130/analysis-workspace/analysis.py"
    with ZipFile(SNAPSHOT) as z:
        assert z.read(source.relative_to(ROOT).as_posix()) == source.read_bytes()
    query = ("UPDATE eaief_catalog.source_evidence SET authorized=%s WHERE tenant=%s "
             "AND source_key=%s AND entity_id=%s")
    with analysis.metric_catalog(directory / "authority", analysis.METRIC) as (catalog, admin, observer):
        events = []
        for i in range(30):
            values = ("site_east", "file", "metric-catalog")
            assert admin.execute(query, (True, *values)).rowcount == 1
            start = perf_counter_ns()
            allowed = catalog.evaluate("selected-period-analysis", **analysis.QUALIFIERS, as_of=8, known_at=30)
            end = perf_counter_ns()
            assert allowed["status"] == "candidate" and len(allowed["roots"]) == 1
            before = perf_counter_ns()
            assert admin.execute(query, (False, *values)).rowcount == 1
            tx = admin.execute("SELECT pg_current_wal_insert_lsn()::text").fetchone()[0]
            assert observer.execute("SELECT authorized FROM eaief_catalog.source_evidence WHERE tenant=%s "
                                    "AND source_key=%s AND entity_id=%s", values).fetchone() == (False,)
            withdrawn = catalog.evaluate("selected-period-analysis", **analysis.QUALIFIERS, as_of=8, known_at=30)
            observed = perf_counter_ns()
            assert withdrawn["status"] == "no_evidence" and not withdrawn["roots"] and withdrawn["value"] is None
            events.append(dict(round=i+1, source_lsn=tx, reference=allowed["roots"], on_elapsed_ms=(end-start)/1e6,
                               withdraw_to_reader_ms=(observed-before)/1e6, observed=withdrawn["status"]))
    assert len({row["source_lsn"] for row in events}) == len(events)
    p95 = {k: sorted(r[k] for r in events)[math.ceil(0.95 * len(events)) - 1]
           for k in ("on_elapsed_ms", "withdraw_to_reader_ms")}
    save(target, dict(timestamp=datetime.now(timezone.utc).isoformat(), candidate_sha256=digest(SNAPSHOT),
         runner_sha256=digest(Path(__file__)), units="wall-clock ms, nearest rank",
         boundary="One reference PostgreSQL source, one serial catalog reader on loopback. Withdrawal includes the source write and an independent source observation.",
         samples=events, p95=p95, p02_candidate_ms=50, p03_candidate_ms=60000,
         meets_local_limits=(p95["on_elapsed_ms"] <= 50 and p95["withdraw_to_reader_ms"] <= 60000)))


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        run(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
    else:
        with TemporaryDirectory(prefix="eaief-propagation-") as tmp:
            subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", __file__,
                            "--observe", tmp, sys.argv[1]], check=True, timeout=180)
