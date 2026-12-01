"""Exercise four local 024 C1 operations in the actual Claude Code client with isolated scripted inputs."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
import run_codex_mcp_039 as transport
from verify_system_reuse import ROOT, OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041/claude-protocol"


def run_core(home,out):
    sys.path[:0]=[str(home),str(home/"src")]
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    transport.GUEST=out/"programs/claude_mcp_guest_041.py"
    transport.JAIL=SELF.with_name("claude_mcp_guest_039.sh")
    pg=transport.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    with TemporaryDirectory(prefix="eaief-claude-protocol-") as tmp:
        scratch=Path(tmp)
        with demo(home/".runtime/verified",pg,scratch/"core") as host,serve(host["host"]) as http:
            window=transport.client_phase("local-c1",scratch/"mail",home,http,host["tokens"]["agent-one"],out/"channel")
            with closing(sqlite3.connect(host["origin"])) as origin:
                audit=origin.execute("SELECT generation,operation,transport,outcome,at FROM host_audit ORDER BY sequence").fetchall()
            with closing(sqlite3.connect(host["sink"]["sink"])) as sink:
                rows=sink.execute("SELECT id,peer FROM receive").fetchall()
            immutable(out/"core.json",dict(window=window,trace=http["trace"],audit=audit,receiver=rows))


def run(attempt):
    from hashlib import file_digest
    assert len(attempt)==3 and attempt.isdigit()
    out=AREA/attempt
    end=out/"end.json"
    if end.exists():
        return ref(end)
    programs=out/"programs"
    programs.mkdir(parents=True,exist_ok=False)
    for name in ("claude_mcp_guest_041.py","codex_mcp_guest_039.py"):
        shutil.copyfile(SELF.with_name(name),programs/name)
    prior=ref(OUT.parent/"remediation-039/claude-mcp/run/001/registration.json")
    old=read(checked(prior))
    for name,digest in old["components"].items():
        with (transport.ASSETS/name).open("rb") as f:
            assert file_digest(f,"sha256").hexdigest()==digest
    ledger=read(OUT.parent/"dispatch/current.json")["ledger"]
    assert read(checked(ledger))["nodes"]["S-SCOPE-W11-T03"]["state"]=="AUTO_ADMITTED"
    plan=immutable(out/"registration.json",dict(program=ref(SELF),verifier=ref(SELF.with_name("verify_claude_protocol_041.py")),
        guest=ref(programs/"claude_mcp_guest_041.py"),stdio=ref(programs/"codex_mcp_guest_039.py"),
        jail=old["jail"],transport=old["transport"],candidate=old["candidate"],assets=prior,ledger=ledger,
        registered=transport.now(),control="C1",principal="agent-one",recipient="agent-two",
        criterion="Only a local scripted Messages endpoint selects the five calls. The real Claude Code process must initialize MCP, enumerate tools, request the prescribed four C1 business operations, and consume the tool results. Independent host and recipient SQLite observations are required. No claim about vendor model quality, account entitlement or remote policies."))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    start=transport.now()
    with TemporaryDirectory(prefix="eaief-claude041-product-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch)
        candidate_env.CANDIDATE=checked(old["candidate"])
        candidate_env.stage(home,"trial")
        worker=subprocess.run([transport.SERVICE,"-I","-B","-X","utf8",SELF,"child",home,out],capture_output=True,timeout=145)
        (out/"worker.log").write_bytes(worker.stdout+worker.stderr)
    files=[p for p in (out/"channel").glob("*") if p.is_file()]
    files.extend(p for p in [out/"core.json",out/"worker.log"] if p.is_file())
    return immutable(end,dict(registration=plan,started=start,finished=transport.now(),code=worker.returncode,
                              raw=[ref(p) for p in sorted(files)]))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:
        run_core(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        print(run(sys.argv[1]))
