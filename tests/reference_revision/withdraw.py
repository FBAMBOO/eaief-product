"""Observe withdrawal of the pilot's registered reference metric through its actual PostgreSQL authority."""
from datetime import datetime, timezone
from pathlib import Path
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pilot import ROOT, REVISED, digest, save


def observe(home, pilot, out, candidate=REVISED):
    out.mkdir(parents=True, exist_ok=False)
    work = ROOT / "integrations/20261130/analysis-workspace"
    with ZipFile(candidate) as package:
        for relative in ["integrations/20261130/analysis-workspace/analysis.py", "tests/catalog/source_fixture.py",
                         "src/eaief/relations/__init__.py", "src/eaief/catalog/__init__.py"]:
            assert (ROOT / relative).read_bytes() == package.read(relative)
    sys.path.insert(0, str(work))
    import analysis
    now = lambda: datetime.now(timezone.utc).isoformat()
    source = pilot / "source.sqlite"
    started = now()
    bound = json.loads((pilot / "metric.json").read_bytes())
    registered = dict(bound["profile"], watermark=bound["watermark"])
    with analysis.metric_catalog(home / "registry", registered, expected=registered) as (catalog, admin, observer):
        def read_metric():
            return catalog.evaluate("selected-period-analysis", **analysis.QUALIFIERS, as_of=8, known_at=30)
        def authority():
            rows = observer.execute("SELECT tenant,source_key,entity_id,revision,source_digest,attested,authorized "
                                    "FROM eaief_catalog.source_evidence WHERE tenant=%s AND entity_id=%s",
                                    ("site_east", "metric-catalog")).fetchall()
            return [list(row) for row in rows]
        before, live = authority(), read_metric()
        assert before and all(row[-1] is True for row in before) and live["status"] == "candidate" and live["value"] == registered
        changed = admin.execute("UPDATE eaief_catalog.source_evidence SET authorized=false WHERE tenant=%s "
                                "AND source_key=%s AND entity_id=%s AND authorized=true",
                                ("site_east", "file", "metric-catalog")).rowcount
        cut = now()
        after, result = authority(), read_metric()
        assert changed == 1 and all(row[-1] is False for row in after)
        assert result["status"] == "no_evidence" and result["value"] is None and not result["roots"]
        blocked = analysis.query_source(catalog, source, 20, home / "query", "selected-period-analysis")
        assert blocked["state"] == "blocked" and "rows" not in blocked and not (home / "query").exists()
        save(out / "readback.json", dict(scope="Disposable reference pilot metric grant",
             source_sha256=digest(source), catalog_definition_sha256=digest(pilot / "metric.json"),
             original_pilot_protocol_sha256=digest(pilot / "protocol.json"), began=started,
             withdrew=cut, independently_observed=now(), authority_before=before, authority_after=after,
             metric_before=live, metric_after=result, next_request=blocked, candidate_sha256=digest(candidate),
             source_changes=changed, source_opened_after_withdrawal=False, runner_sha256=digest(Path(__file__))))


if __name__ == "__main__":
    if sys.argv[1] == "--observe":
        observe(*[Path(v).resolve() for v in sys.argv[2:]])
    else:
        with TemporaryDirectory(prefix="eaief-readback-") as tmp:
            subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", __file__, "--observe",
                            tmp, *sys.argv[1:]], check=True, timeout=90)
