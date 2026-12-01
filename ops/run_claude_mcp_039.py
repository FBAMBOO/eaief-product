"""Run the real Claude health commands against the same staged product over MCP stdio."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
import run_codex_mcp_039 as transport

ROOT=transport.ROOT
BASE=ROOT/"evidence/system-revision/005"
RUN=BASE/"remediation-039/claude-mcp/run/001"
GUEST=SELF.with_name("claude_mcp_guest_039.py")


def execute(home):
    from contextlib import closing
    import sqlite3
    sys.path[:0]=[str(home),str(home/"src")]
    from adapters.agent.reference.demo import demo
    from adapters.agent.reference.http import serve
    pg=transport.TEMP/"eaief-dev-51fad9a6/core-pg/pgsql/bin"
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    transport.GUEST,transport.JAIL=GUEST,GUEST.with_suffix(".sh")
    with TemporaryDirectory(prefix="eaief-claude-c1-") as scratch:
        scratch=Path(scratch)
        with demo(home/".runtime/verified",pg,scratch/"core") as host,serve(host["host"]) as http:
            window=transport.client_phase("discovery",scratch/"mail",home,http,host["tokens"]["agent-one"],RUN/"discovery")
            with closing(sqlite3.connect(host["origin"])) as db:
                audit=db.execute("SELECT generation,operation,transport,outcome,at FROM host_audit ORDER BY sequence").fetchall()
            with closing(sqlite3.connect(host["sink"]["sink"])) as db:
                rows=db.execute("SELECT id,peer FROM receive").fetchall()
            (RUN/"core.json").write_text(json.dumps(dict(window=window,trace=http["trace"],audit=audit,recipient_rows=rows)),
                encoding="utf8")


def main():
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    from verify_system_root_causes_025 import immutable
    from verify_system_reuse import ref,read,checked
    RUN.mkdir(exist_ok=True,parents=True)
    reference=read(transport.AREA/"run/001/registration.json")
    supplied=read(checked(reference["supply"]))["components"]
    pins={}
    for name in ("runtime.tgz","claude"):
        with (transport.ASSETS/name).open("rb") as f: pins[name]=file_digest(f,"sha256").hexdigest()
        assert pins[name]==supplied[name]["sha256"]
    planfile=RUN/"registration.json"
    reg=immutable(planfile,dict(registered_at=read(planfile)["registered_at"] if planfile.exists() else transport.now(),
        candidate=reference["candidate"],ledger=reference["ledger"],dataset=reference["fixture"],authority=reference["authority"],
        supply=reference["supply"],components=pins,driver=ref(SELF),transport=ref(Path(transport.__file__)),
        guest=ref(GUEST),jail=ref(GUEST.with_suffix(".sh")),stdio=ref(SELF.with_name("codex_mcp_guest_039.py")),
        oracle=ref(SELF.with_name("verify_claude_mcp_039.py")),
        operations=["register synthetic local server","list registered server health","get registered server health"],
        requirement="Both actual native CLI health commands confirm connection and have a separately identifiable genuine Claude peer handshake with the installed product. Record the negotiated surface. No business tool call or model generation requested."))
    end=RUN/"end.json"
    if end.exists():
        result=read(end)
        assert result["registration"]==reg
        for p in result["raw"]:checked(p)
        return ref(end)
    assert not (RUN/"worker.log").exists()
    start=transport.now()
    with TemporaryDirectory(prefix="eaief-039-claude-product-",ignore_cleanup_errors=True) as t:
        home=Path(t).resolve()
        candidate_env.CANDIDATE=checked(reference["candidate"])
        candidate_env.stage(home,"trial")
        r=subprocess.run([transport.SERVICE,"-I","-B","-X","utf8",SELF,"child",home],capture_output=True,timeout=170)
        (RUN/"worker.log").write_bytes(r.stdout+r.stderr)
        r.check_returncode()
    files=["core.json","worker.log",*["discovery/"+n for n in ("client.json","mcp-wire.json","guest.log")]]
    return immutable(end,dict(registration=reg,started=start,ended=transport.now(),raw=[ref(RUN/n) for n in files]))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:execute(Path(sys.argv[2]))
    else:print(main())
