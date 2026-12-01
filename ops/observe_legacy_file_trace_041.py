"""Trace ordinary 024 registry reads to their own synthetic SQLite file before and after online backup."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from legacy_pid_trace_041 import FLAGS, PROVIDER, decode, session
from verify_system_reuse import ROOT, OUT, checked, read, ref
from verify_system_root_causes_025 import immutable
from system_choice_regression_025 import SERVICE, stamp

AREA = OUT.parent / "remediation-041/legacy-file-trace"
SELF = Path(__file__).resolve()
SAMPLE = b"EAIEF individual file read and write calibration 041"


def worker(home, database):
    sys.path.insert(0,str(home / "src"))
    from eaief.registry import TypeRegistry
    token = sys.stdin.readline().strip()
    actor = TypeRegistry(home / ".runtime/verified/F11/contracts",database,token)
    print("ready",flush=True)
    assert sys.stdin.readline().strip() == "measure"
    operations = []
    calibration = database.parent.parent / "positive-control.bin"
    start = stamp()
    with calibration.open("wb",buffering=0) as stream:
        stream.write(SAMPLE)
        os.fsync(stream.fileno())
    with calibration.open("rb",buffering=0) as stream:
        assert stream.read(len(SAMPLE)) == SAMPLE
    operations.append(dict(name="calibration",start=start,end=stamp()))
    for operation in ("read","preview"):
        start = stamp()
        result = getattr(actor,operation)("approved-legacy",1)
        operations.append(dict(name=operation,start=start,end=stamp(),result=result))
    print(json.dumps(operations),flush=True)


def trace(home, store, token, tmp):
    file = tmp / (store.parent.name+".etl")
    with subprocess.Popen([SERVICE,"-I","-B","-X","utf8",SELF,"worker",home,store],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=tmp) as child:
        try:
            child.stdin.write((token+"\n").encode())
            child.stdin.flush()
            if child.stdout.readline().strip() != b"ready":
                raise RuntimeError(child.stderr.read().decode())
            with session(file,child.pid) as state:
                raw, errors = child.communicate(b"measure\n",timeout=25)
                if child.returncode:
                    raise RuntimeError(errors.decode())
            operations = json.loads(raw)
            events = decode(file,child.pid)
        finally:
            if child.poll() is None:
                child.kill()
    observed = []
    objects = {}
    for e in events:
        f = e["fields"]
        if "FileObject" not in f:
            continue
        alias = objects.setdefault(f["FileObject"],len(objects)+1)
        event = dict(id=e["id"],at=e["at"],object=alias)
        name = f.get("FileName") or f.get("FilePath")
        if name:
            parts = Path(name).parts
            matches = [i for i,v in enumerate(parts) if v.casefold()==tmp.name.casefold()]
            event["path"] = "/".join(parts[matches[0]+1:]) if len(matches)==1 else "<outside-fixture>"
        if "IOSize" in f:
            event["requested_bytes"] = int(f["IOSize"],0)
        observed.append(event)
    return dict(pid=child.pid,operations=operations,events=observed,decoded_pid_events=len(events),
                events_lost=state.EventsLost,buffers_lost=state.LogBuffersLost)


def run():
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    old = ref(OUT.parent/"remediation-040/legacy-os-audit/independent-review.json")
    previous = read(checked(old))
    fixture = read(checked(previous["registration"]))["dataset"]
    path = AREA/"registration.json"
    plan = immutable(path,dict(registered=read(path)["registered"] if path.exists() else stamp(),
        program=ref(SELF),session=ref(SELF.with_name("legacy_pid_trace_041.py")),
        verifier=ref(SELF.with_name("verify_legacy_file_trace_041.py")),candidate=previous["candidate"],
        prior=old,fixture=fixture,provider=str(PROVIDER),keywords=FLAGS,pid_filter="EVENT_FILTER_TYPE_PID",
        scope="Two cold ordinary read and preview runs around a SQLite online backup. Positive control must show both file operations on another path. Trace windows are limited to the synthetic worker PID."))
    end = AREA/"end.json"
    if end.exists():
        return ref(end)
    with TemporaryDirectory(prefix="eaief-io-041-") as tmp:
        tmp = Path(tmp).resolve()
        home = tmp/"app"
        home.mkdir()
        candidate_env.CANDIDATE = checked(previous["candidate"])
        candidate_env.stage(home,"trial")
        source,restored = (tmp/n/"registry.sqlite" for n in ("source","restored"))
        for p in (source,restored):
            p.parent.mkdir()
        shutil.copyfile(checked(fixture),source)
        token = secrets.token_urlsafe(32)
        expires = int(time())+1800
        with closing(sqlite3.connect(source)) as db,db:
            subject = ("SIM","SIM:operator","schema_steward","SIM")
            assert db.execute("SELECT DISTINCT tenant,actor,role,environment FROM session_binding WHERE actor=?",(subject[1],)).fetchall()==[subject]
            db.execute("INSERT INTO session_binding VALUES(?,?,?,?,?,?)",(sha256(token.encode()).hexdigest(),*subject,expires))
            assert db.execute("UPDATE resource_grant SET expires=? WHERE tenant=? AND actor=? AND resource=? AND operation IN ('read','migrate')",
                              (expires,*subject[:2],"approved-legacy")).rowcount==2
            assert db.execute("UPDATE ref_reader SET expires=? WHERE tenant=? AND actor=?",(expires,*subject[:2])).rowcount>0
        stages = []
        for p in (source,restored):
            if p == restored:
                with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as a,closing(sqlite3.connect(restored)) as b:
                    a.backup(b)
            before = sha256(p.read_bytes()).hexdigest()
            stage = trace(home,p,token,tmp)
            assert sha256(p.read_bytes()).hexdigest() == before
            stages.append(immutable(AREA/(p.parent.name+".json"),dict(stage,database=p.parent.name+"/registry.sqlite",
                                    before=before,after=sha256(p.read_bytes()).hexdigest(),registration=plan)))
    return immutable(end,dict(registration=plan,stages=stages,finished=stamp()))


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        worker(*(Path(v).resolve() for v in sys.argv[2:]))
    else:
        print(run())
