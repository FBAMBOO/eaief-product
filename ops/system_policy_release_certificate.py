"""Issue the exact installation and impact certificate for one sealed scoped policy release."""
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_source_acceptance import ROOT,BASE,ref,read,save,now
from system_trace_release import paths
from system_release_impact import inventory

def issue(ver):
    out,pkg=paths(ver);previous,old=paths(f"{int(ver)-1:03}");impact=read(out/"impact.json")
    assert impact["candidate"]==ref(pkg) and impact["parent"]==ref(old)
    before,after=inventory(old),inventory(pkg)
    changes=sorted(p for p in before.keys()|after.keys() if before.get(p)!=after.get(p))
    assert changes==sorted(set(impact["changed"])-{"inventory.json"})
    builds=read(pkg.with_name("build.json"));assert builds["candidate_sha256"]==ref(pkg)["sha256"]
    install=[]
    for mode in ("registered","isolated"):
        folder=out/"installation"/ver/mode;receipt=read(folder/"complete.json");close=read(folder/"after-close.json")
        assert receipt["release"]==ver and receipt["clean_install_removed"] and read(folder/"installation.json")["candidate_sha256"]==ref(pkg)["sha256"]
        assert close["exit"]==0 and close["stderr_bytes"]==0 and close["all_service_processes_exited"] and close["listener_closed"]
        install.append(ref(folder/"complete.json"))
    db=BASE/"release-022/actual-audit-ddl/run-001/execution.json"
    report=read(db)
    for mode,n in (("current",7),("reviewed",5),("archived",5)):
        m=read(db.parent/(mode+".json"))
        assert m["database_schemas"] and all(len(v["columns"])==n for v in m["database_schemas"])
        assert len(m["views"])== (8 if mode=="archived" else 9)
    host_failure=BASE/"release-022/reviewed-shutdown/run-001"
    fail=read(host_failure/"observed.json");assert fail["service_closed"] and fail["error"]=="PermissionError"
    with ZipFile(pkg) as z:
        modules={k:after[k] for k in ("src/eaief/context/__init__.py","src/eaief/context/policy.py","src/eaief/audit/001_transactional_events.sql","src/eaief/audit/reviewed_transactional_events.sql","integrations/20261130/context-inspector/reviewed_workflow.py")}
        current_count=len(z.namelist())-1
    save(out/"result.json",dict(issued_at=now(),revision="CR-F2-005",candidate=ref(pkg),parent=ref(old),build=ref(pkg.with_name("build.json")),
        comparison=ref(out/"impact.json"),install=install,installed=install,compiler=ref(Path(__file__).resolve()),previous_members=len(before),
        current_members=current_count,equal_members=sum(before.get(k)==v for k,v in after.items()),subjects=modules,native_historical_schema_on_022=ref(db),
        historical_shutdown_on_022=ref(host_failure/"execution.json"),
        scope="Registered and isolated public reference startup/attach/shutdown completed. For 022 the optional historical nine-view process actually installs the five-column historical audit schema and loads all nine views. Its process closes the server but the original fixture leaves a temporary SQLite handle on Windows; this accessory historically selected runtime is not accepted for clean shutdown on the basis of the two standard installs. Model policy outcomes and evidence eligibility are separately measured for each release."))
if __name__=="__main__":issue(sys.argv[1])

