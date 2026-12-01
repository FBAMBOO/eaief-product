"""Run two fresh Claude senders and a Codex recipient against one unchanged 024 service and inbox."""
from hashlib import file_digest
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
import run_codex_mcp_039 as transport
from verify_system_reuse import ROOT, OUT, checked, read, ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/"remediation-041/cross-host-handoff"


def execute(home):
    previous=transport.client_phase
    def select(phase,mail,product,http,credential,out):
        if phase=="receive":
            transport.GUEST=SELF.with_name("codex_mcp_guest_039.py")
            transport.JAIL=transport.GUEST.with_suffix(".sh")
        else:
            transport.GUEST=SELF.with_name("claude_mcp_guest_041.py")
            transport.JAIL=SELF.with_name("claude_mcp_guest_039.sh")
        return previous(phase,mail,product,http,credential,out)
    transport.client_phase=select
    transport.execute(home,BASE)


def run():
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"))
    import candidate_env
    BASE.mkdir(parents=True,exist_ok=True)
    end=BASE/"end.json"
    if end.exists():
        return ref(end)
    sender=ref(OUT.parent/"remediation-041/claude-protocol/003/receiver-review.json")
    previous=ref(OUT.parent/"remediation-039/codex-mcp/run/001/registration.json")
    old=read(checked(previous))
    with (transport.ASSETS/"claude").open("rb") as f:
        assert file_digest(f,"sha256").hexdigest()==read(checked(old["supply"]))["components"]["claude"]["sha256"]
    for component,digest in old["components"].items():
        with (transport.ASSETS/component).open("rb") as f:
            assert file_digest(f,"sha256").hexdigest()==digest
    inputs=[ref(SELF.with_name(n)) for n in ("claude_mcp_guest_041.py","claude_mcp_guest_039.sh",
                  "codex_mcp_guest_039.py","codex_mcp_guest_039.sh","run_codex_mcp_039.py")]
    ledger=read(OUT.parent/"dispatch/current.json")["ledger"]
    assert read(checked(ledger))["nodes"]["S-SCOPE-W11-T03"]["state"]=="AUTO_ADMITTED"
    reg=immutable(BASE/"registration.json",dict(program=ref(SELF),verifier=ref(SELF.with_name("verify_cross_host_handoff_041.py")),
        candidate=old["candidate"],source=previous,previous_sender=sender,drivers=inputs,ledger=ledger,registered=transport.now(),
        criterion="Two real Claude Code processes with the same authorized synthetic principal must attempt the same handoff, followed by a real Codex session as the registered recipient. One persisted delivery, duplicate suppressed, correct recipient checkpoint and operation readback. Compare MCP and HTTP replies, audited effects, and receiver SQL. Zero vendor model requests."))
    start=transport.now()
    with TemporaryDirectory(prefix="eaief-cross-host-041-",ignore_cleanup_errors=True) as scratch:
        home=Path(scratch).resolve()
        candidate_env.CANDIDATE=checked(old["candidate"])
        candidate_env.stage(home,"trial")
        w=subprocess.run([transport.SERVICE,"-I","-B","-X","utf8",SELF,"child",home],capture_output=True,timeout=230)
        (BASE/"worker.log").write_bytes(w.stdout+w.stderr)
    names=[BASE/n for n in ("origin.json","inbox.sqlite","worker.log")]
    names.extend(p for phase in ("send","reconnect","receive") for p in (BASE/phase).glob("*") if p.is_file())
    return immutable(end,dict(registration=reg,code=w.returncode,started=start,ended=transport.now(),
        raw=[ref(p) for p in sorted(names) if p.is_file()]))


if __name__=="__main__":
    if sys.argv[1:2]==["child"]:
        execute(Path(sys.argv[2]))
    else:
        print(run())
