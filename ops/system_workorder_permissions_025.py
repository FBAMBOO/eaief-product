"""Measure the ordinary work-order write boundary before and after owner withdrawal."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from system_source_acceptance import BASE, now, read, ref, save

OUT = BASE / "remediation-025/source-write-boundary"
PACKAGE = BASE / "release-024/candidate/EAIEF-REF.zip"


def run():
    OUT.mkdir(exist_ok=True)
    protocol = OUT / "registration.json"
    save(protocol, dict(registered_at=now(), candidate=ref(PACKAGE), runner=ref(Path(__file__).resolve()),
        phases=["enabled", "withdrawn", "reenrolled"], orders_per_phase=100, local_target_ms=50,
        rule="For each unique prepared and approved SIM transfer, reopen source permission on submit and verify physical effect and revision independently. Preserve previously committed effects through withdrawal."))
    started = now()
    database = OUT / "source.sqlite"
    assert not database.exists()
    with TemporaryDirectory(prefix="eaief-order-auth-") as tmp, ZipFile(PACKAGE) as z:
        app = Path(tmp)
        import hashlib
        inventory = json.loads(z.read("inventory.json"))
        for member in ("adapters/work_orders/__init__.py", "integrations/20261130/work-orders/transfer.py"):
            data = z.read(member)
            assert hashlib.sha256(data).hexdigest() == inventory[member]
            target = app / member
            target.parent.mkdir(parents=True)
            target.write_bytes(data)
        sys.path[:0] = [str(app), str(app / "integrations/20261130/work-orders")]
        from transfer import WorkOrders, provision
        assert Path(sys.modules[WorkOrders.__module__].__file__).resolve().is_relative_to(app)
        api, roles, prototype = provision(database)
        rows = []
        with closing(sqlite3.connect(database)) as owner:
            with owner:
                owner.execute("update teams set capacity=1000")
            for phase in read(protocol)["phases"]:
                enabled = int(phase != "withdrawn")
                with owner:
                    owner.execute("update principals set enabled=? where role='executor'", (enabled,))
                    owner.executemany("insert into work_orders values('demo',?,'B',7)", [(f"{phase}-{i}",) for i in range(100)])
                for i in range(100):
                    key = f"{phase}-{i}"
                    req = dict(prototype, order=key, intent=key)
                    api.prepare(roles["requester"], req)
                    api.approve(roles["approver"], req, time() + 180)
                    start = perf_counter_ns()
                    try:
                        response = api.submit(roles["executor"], req)
                    except PermissionError as exc:
                        response = {"denied": str(exc)}
                    elapsed = perf_counter_ns() - start
                    state = api.readback(roles["observer"], req)
                    assert ("denied" in response) == (not enabled)
                    rows.append(dict(phase=phase, order=key, elapsed_ns=elapsed, observed=response, readback=state))
                total, = owner.execute("select count(*) from effects").fetchone()
                assert total == (200 if phase == "reenrolled" else 100)
    save(OUT / "observations.json", rows)
    save(OUT / "execution.json", dict(registration=ref(protocol), started_at=started, ended_at=now(),
        receiver=ref(OUT / "observations.json"), authority=ref(database)))


if __name__ == "__main__":
    run()
