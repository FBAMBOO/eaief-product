"""Exercise a local Git receive pipeline against 024's actual signed report deliveries."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from system_source_acceptance import ROOT, BASE, now, ref, read, save

OUT = BASE / "remediation-025/report-ci"
NATIVE = BASE / "retests/bd5cc6932f4ed91a/W08-T03/attempt-001/native"
SELF = Path(__file__).resolve()


def git(folder, *args, data=None, check=True):
    return subprocess.run(["git", "-c", "core.autocrlf=false", "-C", str(folder), *args],
                          input=data, capture_output=True, check=check)


def receive(registration):
    allow = read(registration)["deliveries"]
    for line in sys.stdin:
        _, commit, branch = line.strip().split()
        manifest = json.loads(git(".", "show", commit + ":manifest.json").stdout)
        key = f"{manifest['group']}/{manifest['seq']}"
        payload = git(".", "show", commit + ":report.xlsx").stdout
        if (branch != "refs/heads/" + manifest["group"] or manifest != allow.get(key)
                or sha256(payload).hexdigest() != manifest["sha256"]):
            raise SystemExit("report release does not match its registered delivery")
        print("verified", key, commit, manifest["watermark"], flush=True)


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    plan_path = OUT / "registration.json"
    allow, workbooks, inputs = {}, {}, []
    for folder in sorted(NATIVE.glob("group-*")):
        group = folder.name
        events, database = folder / "events.json", folder / "recipient.sqlite"
        inputs.extend([ref(events), ref(database)])
        doc = read(events)
        marks = {s["round"]: s["watermark"] for s in doc["stages"]}
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for event in doc["deliveries"]:
                receipt = event["native"]
                seq = receipt["seq"]
                k = f"{group}/{seq}"
                payload, = db.execute("select workbook from report_delivery where release_seq=?", (seq,)).fetchone()
                assert sha256(payload).hexdigest() == receipt["sha256"]
                watermark = marks[int(receipt["watermark"].split("-")[1])]
                allow[k] = dict(group=group, seq=seq, action=event["verb"], watermark=watermark,
                                sha256=receipt["sha256"], version=receipt["watermark"], image=receipt["image"])
                workbooks[k] = payload
    assert len(allow) == 66
    if not plan_path.exists():
        save(plan_path, dict(registered_at=now(), candidate=ref(BASE / "release-024/candidate/EAIEF-REF.zip"),
            runner=ref(SELF), prior_native=inputs, deliveries=allow, target="Local synthetic Git receive pipeline",
            oracle="Every publication matches its authorized watermark, image and received workbook. A normal unregistered version is refused. All 30 rollbacks restore the first workbook in the same group."))
    plan = read(plan_path)
    assert plan["deliveries"] == allow and plan["prior_native"] == inputs and plan["runner"] == ref(SELF)
    root = OUT / ("attempt-%03d" % (len(list(OUT.glob("attempt-*"))) + 1))
    root.mkdir()
    started = now()
    rows = []
    try:
        with TemporaryDirectory(prefix="eaief-ci-") as temp:
            local = Path(temp) / "checkout"
            remote = Path(temp) / "receive.git"
            local.mkdir()
            remote.mkdir()
            git(remote, "init", "--bare", "-q")
            git(local, "init", "-q")
            git(local, "config", "user.name", "EAIEF synthetic publisher")
            git(local, "config", "user.email", "fixture@localhost")
            hook = remote / "hooks/pre-receive"
            command = " ".join(shlex.quote(p.as_posix()) for p in (Path(sys.executable), SELF, plan_path))
            hook.write_bytes(("#!/bin/sh\nexec " + command + "\n").encode())
            git(local, "remote", "add", "receiver", str(remote))
            for key, manifest in allow.items():
                group = manifest["group"]
                if manifest["seq"] == 1:
                    git(local, "switch", "--orphan", group)
                (local / "manifest.json").write_bytes(json.dumps(manifest, sort_keys=True).encode())
                (local / "report.xlsx").write_bytes(workbooks[key])
                git(local, "add", "--", "manifest.json", "report.xlsx")
                git(local, "commit", "-qm", key)
                push = git(local, "push", "receiver", "HEAD:refs/heads/" + group)
                head = git(remote, "rev-parse", "refs/heads/" + group).stdout.decode().strip()
                delivered = git(remote, "show", head + ":report.xlsx").stdout
                rows.append(dict(key=key, oid=head, hook=push.stderr.decode().strip(), readback=sha256(delivered).hexdigest()))
            prior = rows[-1]["oid"]
            unregistered = dict(manifest, seq=manifest["seq"] + 1)
            (local / "manifest.json").write_bytes(json.dumps(unregistered).encode())
            git(local, "commit", "-qam", "Unregistered report version")
            refused = git(local, "push", "receiver", "HEAD:refs/heads/" + group, check=False)
            after = git(remote, "rev-parse", "refs/heads/" + group).stdout.decode().strip()
            assert refused.returncode and prior == after
            bundle = root / "receiver.bundle"
            git(remote, "bundle", "create", str(bundle), "--branches")
            save(root / "execution.json", dict(started_at=started, ended_at=now(), registration=ref(plan_path),
                 rows=rows, bundle=ref(bundle), refused=dict(before=prior, after=after, code=refused.returncode,
                 log=refused.stderr.decode()), git=git(local, "--version").stdout.decode().strip()))
    except Exception as exc:
        save(root / "failure.json", dict(started_at=started, ended_at=now(), registration=ref(plan_path),
             error=str(exc), stderr=getattr(exc, "stderr", b"").decode(errors="replace")[-1500:], completed=len(rows)))
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("registration", nargs="?", type=Path)
    args = parser.parse_args()
    if args.registration:
        receive(args.registration)
    else:
        run()
