"""Seal and exercise a 030-based subscriber-only candidate with private component lock copies."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package_isolated import put
import system_subscription_policy_031 as original
from system_subscription_withdrawal_031 import trial, worker, PHASES
from system_source_acceptance import now, read, ref, save

BASE = trial.BASE/"remediation-031/subscriber-audit-component"
PACKAGE = BASE/"candidate/EAIEF-REF.zip"
PARENT = original.delivery.PACKAGE
MEMBER = original.MEMBER
LOCK = "integrations/20261130/context-inspector/development-components.json"
WS = "integrations/20261130/context-inspector/workspace.py"


def digest(raw):
    return sha256(raw).hexdigest()


def build():
    receipt = PACKAGE.with_name("build.json")
    if receipt.exists():
        assert read(receipt)["candidate"] == ref(PACKAGE)
        return
    assert ref(PARENT)["sha256"] == "23aa17fb3e0b97e3747305a770c3368cd4287c39323e17514f94210cf82bd501"
    PACKAGE.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(PARENT) as parent, ZipFile(PACKAGE,"x") as output:
        index = json.loads(parent.read("inventory.json"))
        old = parent.read(LOCK)
        lock = json.loads(old)
        entry = lock["replacements"][MEMBER]
        assert index[MEMBER] == entry["development_sha256"]
        source = (trial.ROOT/MEMBER).read_bytes()
        entry["development_sha256"] = digest(source)
        new = (json.dumps(lock,ensure_ascii=False,indent=2)+"\n").encode()
        script = parent.read(WS)
        assert script.count(digest(old).encode()) == 1
        changes = {MEMBER:source, LOCK:new, WS:script.replace(digest(old).encode(), digest(new).encode())}
        for name in sorted(index):
            raw = parent.read(name)
            assert digest(raw) == index[name]
            value = changes.get(name,raw)
            put(output,name,value)
            index[name] = digest(value)
        put(output,"inventory.json",(json.dumps(index,sort_keys=True,indent=2)+"\n").encode())
    with ZipFile(PACKAGE) as z:
        assert z.testzip() is None and all(digest(z.read(k)) == v for k,v in index.items())
    save(receipt,dict(registered_at=now(),parent=ref(PARENT),candidate=ref(PACKAGE),generator=ref(Path(__file__).resolve()),
         members=sorted([*changes,"inventory.json"]),reviewed_engineering_sha256=entry["reviewed_sha256"],
         scope="Sibling of retrieval candidates. Only the engineering component and its two pins change."))


def markers(raw):
    prefixes = dict(original.MARKERS, permission_denied='raise _SubscriptionPolicyDenied("No active report subscription")',
                    publisher='with closing(sqlite3.connect(self.ledger.as_uri()+"?mode=rw",uri=True)) as db,db:',
                    audit='scope=digest(rfc8785.dumps(', audit_done='raise')
    rows = raw.decode().splitlines()
    begin = next(i for i,row in enumerate(rows) if row.startswith("    def deliver_subscription("))
    result = {}
    for name,prefix in prefixes.items():
        [line] = [i for i,row in enumerate(rows[begin:],begin+1)
                  if (row.strip() == prefix if name == "audit_done" else row.strip().startswith(prefix))]
        result[name] = line
    return result


def execute(home, validator, folder):
    source = (home/MEMBER).resolve()
    assert digest(source.read_bytes()) == read(folder/"protocol.json")["source"]["sha256"]
    current = None
    with (folder/"policy-events.jsonl").open("x",encoding="utf8") as stream:
        def observe(frame,event,arg):
            nonlocal current
            current["events"].append([event,frame.f_lineno,perf_counter_ns()])
            if event == "return" and frame.f_code.co_name == "deliver_subscription":
                stream.write(json.dumps(current,separators=(",",":"))+"\n")
                current = None
            return observe

        def trace(frame,event,arg):
            nonlocal current
            name = frame.f_code.co_name
            if event != "call" or name not in ("_access","deliver_subscription","_deliver_to_subscriber") or Path(frame.f_code.co_filename) != source:
                return None
            if name == "deliver_subscription":
                assert current is None
                current = dict(subscription=frame.f_locals["subscription"],watermark=frame.f_locals["watermark"],events=[],team_reads=[])
            if name in ("deliver_subscription","_deliver_to_subscriber"):
                observe(frame,event,arg)
                return observe
            if current is not None and frame.f_locals["method"] == "read":
                interval = [perf_counter_ns()]
                current["team_reads"].append(interval)
                frame.f_trace_lines = False
                def stop(frame,event,arg):
                    if event == "return":
                        interval.append(perf_counter_ns())
                    return stop
                return stop
            return None

        sys.settrace(trace)
        try:
            worker(home,validator,folder)
        finally:
            sys.settrace(None)


def run():
    build()
    previous = sorted(BASE.glob("attempt-*/end.json"))
    if previous and read(previous[-1])["code"] == 0:
        print(ref(previous[-1]))
        return
    folder = BASE/("attempt-%03d" % (len(list(BASE.glob("attempt-*"))) + 1))
    folder.mkdir()
    prior = original.AREA/"attempt-001/protocol.json"
    spec = read(prior)
    with ZipFile(PACKAGE) as archive:
        raw = archive.read(MEMBER)
    spec.update(candidate=ref(PACKAGE),driver=ref(Path(__file__).resolve()),registered_at=now(),base_protocol=ref(prior),
                source=dict(member=MEMBER,sha256=digest(raw),markers=markers(raw)),build=ref(PACKAGE.with_name("build.json")),
                audit_rule="Require exactly one native denial per withdrawn ID, no denial for success or retry, no raw identifiers, workbook, destination or credential in its journal. Verify unchanged control and historical deliveries. Include denial receipt persistence time separately and in the inclusive policy cost.",
                previous_attempts=[ref(p) for p in previous])
    save(folder/"protocol.json",spec)
    sys.path.insert(0,str(trial.ROOT/"tests/reference_revision/f4"))
    import candidate_env
    candidate_env.CANDIDATE = PACKAGE
    start = now()
    with TemporaryDirectory(prefix="subaudit-",ignore_cleanup_errors=True) as tmp:
        home = Path(tmp).resolve()
        candidate_env.stage(home,"trial")
        proc = subprocess.run([trial.SERVICE,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",home,sys.executable,folder],
                              cwd=trial.TMP.resolve(),capture_output=True,timeout=1500)
        (folder/"process.log").write_bytes(proc.stdout+proc.stderr)
    reg = folder/"protocol.json"
    save(folder/"end.json",dict(registration=ref(reg),candidate=ref(PACKAGE),started_at=start,ended_at=now(),code=proc.returncode,
         raw=[ref(p) for p in sorted(folder.rglob("*")) if p.is_file() and p != reg]))
    proc.check_returncode()
    print(ref(folder/"end.json"))


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        execute(Path(sys.argv[2]),sys.argv[3],Path(sys.argv[4]))
    else:
        run()
