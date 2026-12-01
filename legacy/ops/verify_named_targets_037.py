"""Inventory only local reference bindings and distinguish client software from a dedicated target."""
from datetime import datetime,timezone
from pathlib import Path
import shutil
import subprocess

from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

RUN=OUT.parent/"remediation-037/node-work/named-targets"
SELF=Path(__file__).resolve()


def inventory():
    legacy=ref(RUN/"observations.json")
    result=read(checked(legacy))
    assert result["probe_sha256"]==ref(SELF.with_name("probe_named_targets_037.ps1"))["sha256"]
    for pin in result["approved_source_records"]:
        checked(pin)
    current=RUN/"isolated-registry.json"
    if current.exists():
        r=read(current)
        assert r["program"]==ref(SELF) and r["local_observation"]==legacy
        for pin in r["governed_fixtures"]:
            checked(pin)
        return ref(current)
    def shell(args):
        return subprocess.run(args,capture_output=True,cwd=ROOT,timeout=18)
    remote=shell(["git","remote"])
    assert remote.returncode==0
    count=len(remote.stdout.splitlines())
    engines={}
    if shutil.which("docker"):
        for context in ("default","desktop-linux","desktop-windows"):
            exists=shell(["docker","context","inspect",context,"--format","{{.Endpoints.docker.Host}}"])
            local=exists.returncode==0 and exists.stdout.decode().strip().startswith("npipe:////./pipe/")
            row=dict(named_context_exists=exists.returncode==0,uses_local_named_pipe=local)
            if local:
                query=shell(["docker","--host",exists.stdout.decode().strip(),"ps","--all","--filter","name=eaief","--format","{{.Names}}"])
                row["query_succeeded"]=query.returncode==0
                row["eaief_containers"]=query.stdout.decode().splitlines() if query.returncode==0 else None
            engines[context]=row
    fixtures=ROOT/"evidence/reference-revision/20261130/admission"
    pins=[ref(fixtures/group/"fixture.json") for group in ("w08-platform-004","w11-host-004","vendor-chat-008","vendor-clients-007")]
    admitted={p.name for p in (ROOT/".runtime").iterdir() if p.is_dir()}
    # Shared business SQL and cloud profiles cannot be identified as disposable EAIEF targets.
    assert count==0 and result["related_windows_services"]==[] and result["eaief_user_or_machine_odbc_dsn_names"]==[]
    assert not any(row.get("eaief_containers") for row in engines.values())
    return immutable(current,dict(at=datetime.now(timezone.utc).isoformat(),program=ref(SELF),local_observation=legacy,
        repo_dedicated_remotes=count,repo_github_workflows=(ROOT/".github/workflows").is_dir(),local_docker_contexts=engines,
        runtime_top_level_folders=sorted(admitted),governed_fixtures=pins,missing_bindings={
            "fabric_warehouse":["EAIEF-isolated workspace and Warehouse item","synthetic mirror or seed source","allowed SQL reader for same-watermark key confirmation"],
            "onelake":["EAIEF-isolated tenant/workspace and lakehouse item or storage URI","writer and independent same-watermark reader"],
            "ssrs":["dedicated report service and folder","deployment/subscription identity and test recipient"],
            "hosted_ci":["EAIEF-dedicated project/repository and runner","release target, deployment identity and readback/rollback observer"],
            "chatgpt_mcp_and_provider":["dedicated tenant/account and actual managed host/tool binding","model id and allowed operation, observed recipient and usage profile"]},
        scope="Read-only local machine/EAIEF registry inspection. Local SDK, CLI, Git, report renderer and Delta Lake measurements remain supported at their exact tested scopes. No shared cloud tenant or business database queried."))


if __name__=="__main__":
    print(inventory())
