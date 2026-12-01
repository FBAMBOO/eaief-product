"""Observe the same C1 account through two real MCP clients, HTTP, and a renewed narrower grant."""
from contextlib import closing
from hashlib import file_digest
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF = Path(__file__).resolve()
sys.path.insert(0, str(SELF.parent))
import run_codex_mcp_039 as transport
from verify_system_reuse import OUT, ROOT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA = OUT.parent / "remediation-041/host-epoch"


def client_fixture(base):
    initial = checked(base).read_text(encoding="utf8")
    start = initial.index('            cp=["checkpoint_revision"]')
    end = initial.index('                request("mcpServer/tool/call"', start)
    phases = '''            cap = ("capabilities", {})
            read = ("invoke", {"operation":"read_operation","arguments":{"generation":2,"fields":["operation_state"]}})
            phases = {"existing":[cap], "renewed":[cap, read, cap]}
            for tool, arguments in phases[sys.argv[2]]:
'''
    code = initial[:start] + phases + initial[end:]
    compile(code, "<local-epoch-client>", "exec")
    return code


def execute(home, out):
    sys.path[:0] = [str(home), str(home/"src")]
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    from adapters.agent.reference.sdk import HostClient
    pg = transport.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"] = str(pg) + os.pathsep + os.environ["PATH"]
    with TemporaryDirectory(prefix="eaief-account-lifecycle-") as tmp:
        scratch = Path(tmp)
        with demo(home/".runtime/verified", pg, scratch/"core") as host, serve(host["host"]) as http:
            token = host["tokens"]["agent-one"]
            transport.GUEST = SELF.with_name("claude_mcp_guest_041.py")
            transport.JAIL = SELF.with_name("claude_mcp_guest_039.sh")
            timings = [transport.client_phase("initial", scratch/"m1", home, http, token, out/"initial")]
            transport.GUEST = out/"epoch-client.py"
            transport.JAIL = SELF.with_name("codex_mcp_guest_039.sh")
            timings.append(transport.client_phase("existing", scratch/"m2", home, http, token, out/"existing"))
            http_before = HostClient(http["port"], token).request()
            renewed = secrets.token_urlsafe(32)
            profile = dict(host["profiles"]["agent-one"], operations=["project_context", "read_operation"], fields=["operation_state"])
            host["enroll"]("agent-one", renewed, 2, profile)
            timings.append(transport.client_phase("renewed", scratch/"m3", home, http, renewed, out/"renewed"))
            http_after = HostClient(http["port"], renewed).request()
            with closing(sqlite3.connect(host["origin"])) as db:
                audit = db.execute("SELECT generation,operation,transport,outcome FROM host_audit ORDER BY sequence").fetchall()
                probes = db.execute("SELECT generation,operation,transport FROM host_probes ORDER BY 1,2,3").fetchall()
            with closing(sqlite3.connect(host["sink"]["sink"])) as db:
                deliveries = db.execute("SELECT id,bytes FROM receive ORDER BY id").fetchall()
            observation = dict(http_before=http_before, http_after=http_after, probes=probes, audit=audit,
                deliveries=[[i,json.loads(data)] for i,data in deliveries], windows=timings, http_trace=http["trace"])
            (out/"core.json").write_text(json.dumps(observation, sort_keys=True), encoding="utf8")


def run(attempt):
    assert len(attempt) == 3 and attempt.isdigit()
    out = AREA/attempt
    out.mkdir(parents=True, exist_ok=True)
    end = out/"end.json"
    if end.exists():
        return ref(end)
    assert not (out/"worker.log").exists()
    parent = ref(OUT.parent/"remediation-041/cross-host-handoff/audited-review.json")
    previous = read(checked(read(checked(parent))["assessment"]))
    old = read(checked(read(checked(previous["end"]))["registration"]))
    drivers = {Path(r["path"]).name:r for r in old["drivers"]}
    for pin in drivers.values():
        checked(pin)
    prior_client = read(checked(old["source"]))
    vendor = read(checked(prior_client["supply"]))["components"]
    for name in ("claude", "codex", "runtime.tgz"):
        with (transport.ASSETS/name).open("rb") as binary:
            assert file_digest(binary, "sha256").hexdigest() == vendor[name]["sha256"]
    fixture = out/"epoch-client.py"
    fixture.write_text(client_fixture(drivers["codex_mcp_guest_039.py"]), encoding="utf8", newline="\n")
    ledger = read(OUT.parent/"dispatch/current.json")["ledger"]
    assert read(checked(ledger))["nodes"]["S-SCOPE-W11-T03"]["state"] == "AUTO_ADMITTED"
    plan = immutable(out/"registration.json", dict(program=ref(SELF), client=ref(fixture), parent=parent,
        candidate=old["candidate"], supply=old["source"], drivers=drivers, ledger=ledger,
        verifier=ref(SELF.with_name("verify_host_epoch_041.py")), registered=transport.now(),
        criterion="Same account, generation and MCP transport retain four measured operations across Claude and Codex. Plain HTTP has its own measured set. A new authenticated generation with a narrower profile starts unmeasured; only a successful read becomes available. One handoff and zero additional receiver writes."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    start = transport.now()
    with TemporaryDirectory(prefix="eaief-host-epoch-product-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp).resolve()
        candidate_env.CANDIDATE = checked(old["candidate"])
        candidate_env.stage(home, "trial")
        result = subprocess.run([transport.SERVICE, "-I", "-B", "-X", "utf8", SELF, "child", home, out],
                                capture_output=True, timeout=240)
        (out/"worker.log").write_bytes(result.stdout + result.stderr)
    raw = [ref(p) for p in sorted(out.rglob("*")) if p.is_file() and p.name not in {"epoch-client.py","registration.json"}]
    return immutable(end, dict(registration=plan, started=start, finished=transport.now(), code=result.returncode, raw=raw))


if __name__ == "__main__":
    if sys.argv[1:2] == ["child"]:
        execute(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        print(run(sys.argv[1]))
