"""Issue the installation certificate and state the exact scope of each historical lifecycle observation."""
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths
from system_release_impact import inventory

def run():
    out,pkg=paths("024");prior,parent=paths("023")
    p=read(out/"impact.json");assert p["candidate"]==ref(pkg) and p["parent"]==ref(parent)
    old,new=inventory(parent),inventory(pkg)
    delta=sorted(s for s in old.keys()|new.keys() if old.get(s)!=new.get(s))
    assert delta==sorted(set(p["changed"])-{"inventory.json"})
    builds=read(pkg.with_name("build.json"));assert builds["candidate_sha256"]==ref(pkg)["sha256"]
    receipts=[]
    for mode,f in (("registered",out/"installation/024/registered"),("isolated",out/"installation/024-r2/isolated")):
        end=read(f/"complete.json");native=read(f/"after-close.json")
        assert end["mode"]==mode and end["release"]=="024" and end["clean_install_removed"]
        assert native["exit"]==0 and native["stderr_bytes"]==0 and native["all_service_processes_exited"] and native["private_workspace_removed"] and native["pg_data_and_private_root_removed"]
        assert read(f/"installation.json")["candidate_sha256"]==ref(pkg)["sha256"]
        receipts.append(ref(f/"complete.json"))
    owner=read(out/"installation/ownership.json");assert owner["clients"] and all(c["native_runner"]==["system_matrix_retest_024.py"] for c in owner["clients"])
    modes=out/"actual-audit-ddl/run-001/execution.json";d=read(modes)
    for mode,kind in (("current","current"),("reviewed","historical"),("archived","historical")):
        assert d["summary"][mode]["ready"] and set(d["summary"][mode]["native_schema"])=={kind}
    retirement=out/"reviewed-shutdown/run-001/observed.json";r=read(retirement)
    assert r["private_root_removed"] and r["service_closed"] and len(r["views"])==9
    first=out/"owned-handles/run-001/execution.json";second=out/"owned-handles/run-002/execution.json"
    assert read(first)["exit"]!=0 and read(second)["exit"]!=0
    obs=read(second.parent/"reviewed-first.json");assert len(obs["observed_connections"])==12 and len(obs["closed_after_provider_return"])==12 and all(c[1] for c in obs["closed_after_provider_return"]) and "WinError 5" in obs["error"]
    save(out/"result.json",dict(revision="CR-F2-005",issued_at=now(),candidate=ref(pkg),parent=ref(parent),install=receipts,installed=receipts,build=ref(pkg.with_name("build.json")),
        comparison=ref(out/"impact.json"),compiler=ref(Path(__file__).resolve()),current_members=len(new),previous_members=len(old),equal_members=sum(old.get(s)==v for s,v in new.items()),
        installation_alarm=ref(out/"installation/ownership.json"),original_failed_synthetic_history=[ref(BASE/("release-"+v)/"reviewed-shutdown/run-001/execution.json") for v in ("022","023")],
        historical_normal_close=ref(retirement.parent/"execution.json"),live_ddl_modes=ref(modes),additional_handle_observations=[ref(first),ref(second)],
        scope="Two normal installations and immediate native shutdown, actual current/archived DDL in three modes, and ordinary nine-view historical close proved on this distribution. The first isolated alarm included another live model matrix's PostgreSQL service; the independent fresh install passed the original strict observer. During extra handle instrumentation, the first stronger in-use assertion failed; on the second probe, twelve original owning-thread checks observed closed handles, later main-thread checks classified eight of twelve as closed, and an extra cleanup harness hit a Windows read-only git pack. Repeated lifecycle outcomes are issued separately."))
if __name__=="__main__":run()

