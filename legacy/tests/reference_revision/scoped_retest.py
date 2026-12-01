"""Run the exact admitted package against scoped knowledge-retention or deletion-observability fixtures."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import sqlite3
from statistics import quantiles
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
import types
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
from assess_reference_admission import OUT, REV, REVIEWER, content, read, ref, write


def newer_version(product, raw):
    from authority_fixture import NativeKnowledge, SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers, initialize_projection
    raw.mkdir()
    owner = NativeKnowledge(raw, tenants=("tenant-A",))
    source = raw / "consumer.sqlite"
    prior = raw / "prior.sqlite"
    initialize_projection("reference",source)
    def service(role):
        return owner.service(ROOT/".runtime/verified",role,"tenant-A")
    consumer = KnowledgeConsumers(service("reader"),{"reference":source})
    key = "monthly-rate"
    def publish(revision):
        doc,body,verified,approved = owner.content("tenant-A",key,revision,epoch=revision)
        service("author").feedback(doc,body)
        for seq,(role,stage,proof) in enumerate([("verifier","verified",verified),
                ("business_approver","accepted",approved),("publisher","active",None)],2):
            service(role).transition(key,revision,seq,stage,proof_ref=proof)
        consumer.cache("reference",key,revision,SCOPE)
        return body
    first = publish(1)
    with closing(sqlite3.connect(source)) as live,closing(sqlite3.connect(prior)) as backup:
        live.backup(backup)
    service("security").transition(key,1,5,"revoked",reason="reference source correction")
    second = publish(2)
    observations = []
    for attempt in range(2):
        restored = consumer.restore("reference",prior)
        assert restored == 0
        direct = service("reader").read(key,2,SCOPE)
        current = consumer.read("reference",key,2,SCOPE)
        assert direct == current == second and second != first
        with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            actual = db.execute("SELECT revision,body FROM projection WHERE tenant='tenant-A' AND knowledge_id=?",(key,)).fetchall()
        assert actual == [(2,second)]
        observations.append(dict(round=attempt+1,restored_eligible_backup_rows=restored,
            native_revision=actual[0][0],source_sha256=hashlib.sha256(direct).hexdigest(),recipient_sha256=hashlib.sha256(current).hexdigest()))
    with closing(sqlite3.connect(owner.auth)) as db,db:
        db.execute("UPDATE principals SET enabled=0")
    (raw/"readback.json").write_text(json.dumps(observations,indent=2),encoding="utf8")


def inner(node, product, raw, release):
    # All product modules are loaded from the newly unpacked package. The test driver is external.
    if node == "W10-T03":
        path = product / "tests/knowledge/consumers.py"
        shutil.copyfile(ROOT / "tests/knowledge/consumers.py", path)
        old = types.ModuleType("seal")
        def report(_root, previous_node, out, components, scope, replay):
            assert previous_node == "W10-T02" and out == raw
            # The original emitter registers a different frozen card. Use the actual current receipt.
            (out / "tested-components.json").write_text(json.dumps(
                {p:hashlib.sha256((product / p).read_bytes()).hexdigest() for p in components}
            ), encoding="utf8")
        old.seal = report
        sys.modules["seal"] = old
        runpy.run_path(str(path))["run"](ROOT / ".runtime/verified", raw)
        if release == "007":
            newer_version(product, raw/"same-key-recovery")
    else:
        path = product / "tests/reference_revision/source_deletions.py"
        native = read(OUT / "w04-sources-004/asset-boundary-r2.json")["source_native_implementation"]
        content(native)
        external = ["tests/reference_revision/source_deletions.py",native["path"],"tests/sources/seal.py",
                    "integrations/20261130/system-integration/source_ports.py"]
        for name in external:
            (product / name).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / name, product / name)
        kind = read(OUT / "w04-sources-005/asset-boundary.json")["scopes"][node]["kind"]
        runpy.run_path(str(path))["run"](kind, ROOT / ".runtime/verified",
            Path(gettempdir()) / "eaief-dev-51fad9a6/core-pg/pgsql/bin", raw)


def checkpoint(node, folder, key):
    subject = ref(folder / (key + ".json"))
    auth = ref(folder / (key + "-authorization.json"))
    grant = json.loads(content(auth))["grant"]
    head = read(REV / "dispatch/current.json")["ledger"]
    nodes = json.loads(content(head))["nodes"]
    permit = nodes[key]
    choices = permit.get("grants") or {permit.get("receipt"):permit}
    receipt, = [r for r,v in choices.items() if v.get("subject") == subject and v.get("state") == "ACCEPTED"]
    now = datetime.now(timezone.utc).isoformat()
    assert grant["from"] <= now < grant["until"] and not nodes[node]["waiting_on"]
    return dict(node_id=node, permit=key, receipt=receipt, subject=subject, central_ledger=head,
                checked_at=now, state=nodes[node]["state"], target_sha256=grant["candidate"]["sha256"])


def summarize(node, raw):
    if node == "W10-T03":
        def lines(name):
            return [json.loads(x) for x in (raw / name).read_text(encoding="utf8").splitlines()]
        checks = lines("checks.jsonl")
        timing = lines("measurements.jsonl")
        by_consumer = defaultdict(list)
        for record in timing:
            by_consumer[record["consumer"]].append(record["elapsed_seconds"])
        assert all(c["passed"] for c in checks)
        assert len(by_consumer) == 8 and all(len(v) == 30 for v in by_consumer.values())
        assert len(lines("reuse.jsonl")) == 64
        p95 = {name:quantiles(v, n=100, method="inclusive")[94] for name,v in by_consumer.items()}
        assert all(v <= 60 for v in p95.values())
        # Actual transient principals are no longer needed. Clear the enabled flags before archival.
        with closing(sqlite3.connect(raw / "native-authority.sqlite")) as db, db:
            db.execute("UPDATE principals SET enabled=0")
            enabled = db.execute("SELECT count(*) FROM principals WHERE enabled!=0").fetchone()[0]
        assert enabled == 0
        return dict(checked=len(checks),succeeded=sum(c["passed"] for c in checks),
            held_sessions=sum(c["case"].endswith("/custody original") for c in checks),
            denied_old_restores=sum(c["case"].endswith("/restored old copy") for c in checks),
            observations=len(timing),per_consumer_p95_seconds=p95,reuse_tasks=64,enabled_credentials_after=enabled)
    regular = read(raw / "complete-source/checks.json")
    native = read(raw / "complete-source/native.json")
    coverage = read(raw / "checks.json")
    assert len(regular) == 9 and all(c["passed"] for c in regular)
    assert len(coverage["checks"]) == 61 and all(c["expected"] == c["actual"] for c in coverage["checks"])
    assert [x[3:] for x in native["native_events"]] == [[1,"put"],[2,"delete"]]
    assert [x[3:] for x in coverage["events"]] == [[1,"put"],[2,"delete"],[3,"delete"]]
    return dict(positive=len(regular),completeness=len(coverage["checks"]),new_cluster=coverage["cluster"],
                native_coverage=coverage["coverage"],events=coverage["events"],authority=coverage["source_authority"])


def run(node, release):
    knowledge = node == "W10-T03"
    folder = OUT / ("knowledge-retention-"+release if knowledge else "w04-sources-005")
    key = "S-SCOPE-" + node
    subject = read(folder / (key + ".json"))
    grant = subject["grant"]
    run_dir = folder / ("executions" if knowledge else "complete-retest") / node
    start = checkpoint(node, folder, key)
    parent = "ENTRY-I-" + ("KNOWLEDGE" if knowledge else "SOURCE")
    entry_start = checkpoint("TRIAL-I-" + parent[8:], folder, parent)
    run_dir.mkdir(parents=True, exist_ok=False)
    write(run_dir / "before.json", {"card":start,"interface":entry_start})
    asset = json.loads(content(subject["dataset_manifest"]))
    if knowledge:
        content(asset["harness"])
        content(asset["fixture"])
    else:
        for f in asset["pinned_components"].values():
            content(f)
    content(grant["candidate"])
    content(grant["oracle"])
    with TemporaryDirectory(prefix="ert-") as scratch:
        temp = Path(scratch).resolve()
        product = temp / "app"
        product.mkdir()
        with ZipFile(ROOT / grant["candidate"]["path"]) as z:
            inventory = json.loads(z.read("inventory.json"))
            for name,pin in inventory.items():
                dest = (product / name).resolve()
                assert dest.is_relative_to(product)
                buf = z.read(name)
                assert hashlib.sha256(buf).hexdigest() == pin
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.write_bytes(buf)
        completed = subprocess.run([sys.executable, "-I","-B","-X","utf8",__file__,"--inner",node,str(product),str(temp / "raw"),release],
                                   encoding="utf8", errors="replace", capture_output=True, timeout=600)
        write(run_dir / "command.json",dict(exit_code=completed.returncode,stdout=completed.stdout,stderr=completed.stderr))
        completed.check_returncode()
        observations = summarize(node,temp / "raw")
        shutil.copytree(temp / "raw",run_dir / "raw")
    end = checkpoint(node, folder, key)
    entry_end = checkpoint("TRIAL-I-" + parent[8:], folder, parent)
    write(run_dir / "after.json", {"card":end,"interface":entry_end})
    raw = write(run_dir / "native.json",dict(observations=observations, files=[ref(f) for f in sorted((run_dir / "raw").rglob("*")) if f.is_file()]))
    for target,pin,begin,finish in [(node,key,start,end),("TRIAL-I-KNOWLEDGE",parent,entry_start,entry_end)] if knowledge else [(node,key,start,end)]:
        author = ref(folder / (pin + "-authorization.json"))
        valid = json.loads(content(author))["grant"]
        fields = {k:valid[k] for k in ("environment","tenant","account","operation","oracle")}
        permit = write(run_dir / (target + "-window.json"),dict(**fields, start=begin, finish=finish, authority=author))
        print(write(run_dir / (target + ".json"),dict(node=target,producer=REVIEWER,environment=grant["environment"],
            candidate=grant["candidate"],dataset_manifest=subject["dataset_manifest"],data_origin="SYNTHETIC",
            operations=valid["operation"],execution_permit=permit,native=raw,command=ref(run_dir / "command.json"))))


if __name__ == "__main__":
    if sys.argv[1] == "--inner":
        inner(sys.argv[2],Path(sys.argv[3]),Path(sys.argv[4]),sys.argv[5])
    else:
        run(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else "004")
