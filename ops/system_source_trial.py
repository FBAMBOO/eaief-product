"""Exercise ordinary catalog reads, deletion, withdrawal and receipt reconciliation on the packaged release."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_dispatch as dispatch
from reference_dispatch import atomic, decode, encoded, read, ref, require, sha256

sys.path.insert(0,str(dispatch.ROOT/"tests/reference_revision"))
import identity_source_trial as fixture


def run():
    base = dispatch.RUN/"source-identity"
    base.mkdir(parents=True,exist_ok=True)
    with dispatch.case_writer(base):
        folder = base / ("attempt-%03d" % (len(list(base.glob("attempt-*")))+1))
        folder.mkdir()
    selection = decode(dispatch.old.ACTIVE.read_bytes())
    pointer = decode((dispatch.QUEUE/"current.json").read_bytes())["ledger"]
    ledger = read(pointer)
    require(selection["candidate_sha256"] == ledger["baseline"] and selection["revision"] == ledger["revision"] == dispatch.REVISION,
            "Wrong active reference baseline")
    scope = {k:ledger["nodes"][k]["receipt"] for k in ("ENTRY-I-IDENTITY","ENTRY-I-SOURCE")
             if ledger["nodes"][k]["state"] == "AUTO_ADMITTED"}
    require(len(scope)==2, "Source trial is not admitted")
    candidate = dispatch.old.RUN/"reference-product-013/EAIEF-REF.zip"
    started = datetime.now(timezone.utc)
    approved = dict(revision=dispatch.REVISION, baseline_sha256=ledger["baseline"], candidate=ref(candidate)["sha256"],
                    ledger=pointer,scope=scope,created_at=started.isoformat(),operation="normal reference source lifecycle",
                    inputs=dict(candidate=ref(candidate),dataset=ref(fixture.FIXTURE),runner=ref(Path(__file__).resolve()),
                                harness=ref(Path(fixture.__file__)),receiver=ref(dispatch.ROOT/"tests/sources/tool_observer.py")),
                    data_origin="SYNTHETIC",isolation="two synthetic tenants, private PostgreSQL and SQLite, loopback HTTP and local file",
                    limits=decode(fixture.FIXTURE.read_bytes())["limits"],
                    expected=dict(east_before={"shared":"east-007"},west_before={"shared":"west-007"},
                                  east_after_deletion={},west_after={"shared":"west-007","west-new":"west-fresh-007"},
                                  west_incomplete={},east_revoked="authorization_denied",extra_calls_after_revoke=0,
                                  receipt_states=["unknown","verified","verified"],unique_actual_reads=1))
    approved.update({"from":started.isoformat(),"until":(started+timedelta(minutes=10)).isoformat()})
    atomic(folder/"registration.json",encoded(approved))
    try:
        with TemporaryDirectory(prefix="eaief-005-source-") as temporary, ZipFile(candidate) as archive:
            install = Path(temporary).resolve()
            for name, pin in decode(archive.read("inventory.json")).items():
                target = (install/name).resolve()
                raw = archive.read(name)
                require(target.is_relative_to(install) and sha256(raw).hexdigest()==pin, "Candidate member mismatch")
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(raw)
            fixture.execute(install,folder,approved)
    except BaseException as error:
        atomic(folder/"end.json",encoded(dict(ended_at=dispatch.stamp(),outcome="ERROR",reason=str(error),registration=ref(folder/"registration.json"))))
        raise
    atomic(folder/"end.json",encoded(dict(ended_at=dispatch.stamp(),outcome="OBSERVED",registration=ref(folder/"registration.json"),
                                         audit=ref(folder/"audit.json"))))
    print(folder)


if __name__ == "__main__":
    run()
