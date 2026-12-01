"""Independently verify both native 020 installations and their complete source inventories."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_installed import ROOT,OUT,read,ref,checked,inventory,save
FOLDER=OUT.parent/"release-020"

def verify():
    record=ref(FOLDER/"result.json");result=read(checked(record));cand=result["candidate"];parent=result["parent"]
    spec,inv_sha=inventory(cand);old,_=inventory(parent)
    changed=sorted(k for k in old.keys()|spec.keys() if old.get(k)!=spec.get(k))
    assert set(changed)|{"inventory.json"}==set(read(FOLDER/"impact.json")["changed"]) and len(old)==206 and len(spec)==206 and len(set(old)&set(spec))-sum(old[k]!=spec[k] for k in old.keys()&spec.keys())==203
    assert parent==read(OUT/"installed-reference-019.json")["candidate"]
    build=read(checked(result["build"]));assert build["candidate_sha256"]==cand["sha256"]
    evidence=[result["build"],ref(FOLDER/"impact.json"),ref(OUT/"installed-reference-019.json")]
    details={}
    for mode,view in (("registered","U01"),("isolated","U04")):
        folder=FOLDER/"installation"/("020" if mode=="registered" else "020-r2")/mode
        n={"installation":ref(folder/"installation.json"),"startup_attach_and_exit":ref(folder/"complete.json"),"cleanup":ref(folder/"after-close.json")}
        assert n["startup_attach_and_exit"] in result["install"]
        ins,complete,close=[read(checked(n[k])) for k in ("installation","startup_attach_and_exit","cleanup")]
        assert ins["candidate_sha256"]==cand["sha256"] and ins["inventory_sha256"]==inv_sha and ins["validated_members"]==len(spec)
        assert ins["launcher_sha256"]==spec["ops/open_workspace.py"] and not Path(ins["native_path"]).exists()
        assert complete["clean_install_removed"] and complete["release"]=="020" and complete["mode"]==mode
        for name,receipt in complete["results"].items():
            assert checked(receipt)==folder/name
            evidence.append(receipt)
        before,web,attach,exits=[read(folder/name) for name in ("before-close.json","browser.json","browser-attach.json","native-exits.json")]
        responses=[[f"/workspace/{view}",200],["/api/session",200],["/api/views",200],[f"/api/views/{view}",200]]
        assert ins["at"]<=web["at"]<=attach["at"]<=complete["at"]
        assert all(w["view"]==view and w["host"]=="127.0.0.1" and w["port"]==before["loopback_port"] and w["responses"]==responses for w in (web,attach))
        assert exits["powershell"]["pid"]==before["parent"] and all(v["exit"]==0 for v in exits.values()) and len(exits)==3
        assert all(close[k] for k in ("listener_closed","session_removed","private_workspace_removed","pg_data_and_private_root_removed","all_service_processes_exited"))
        assert {c["pid"] for c in before["clusters"]}==set(close["native_pids"]) and len(before["clusters"])==close["native_postmasters"]>0
        assert close["exit"]==close["tracebacks"]==close["pg_duplicate_stop_diagnostics"]==close["stderr_bytes"]==0
        assert not close["remaining_browser_descendants"] and not Path(before["protected_session"]).exists()
        assert (folder/"stderr.log").stat().st_size==0
        evidence.extend([n["startup_attach_and_exit"],ref(folder/"native-exits.json"),ref(folder/"stderr.log")])
        details[mode]=dict(view=view,start_and_reconnect=responses,postmasters_exited=close["native_postmasters"],processes_observed=close["observed_processes"],at=complete["at"])
    check=FOLDER/"installation/020/registered/rejected-configuration.json";bad=read(check);assert bad["exit"]!=0 and bad["no_session"];evidence.append(ref(check))
    fail=read(checked(result["initial_install_failure"]));assert fail["mode"]=="isolated" and fail["candidate"]==cand
    evidence.append(result["initial_install_failure"])
    details["initial_isolated_close"]=fail["reason"]
    return save("installed-reference-020",dict(revision="CR-F2-005",baseline=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],candidate=cand,parent=parent,release=20,
        installation=record,evidence=evidence,recalculator=ref(Path(__file__).resolve()),status="INSTALLED_REFERENCE",details=details,changed_package_members=changed,scope="Both normal reference installations, pinned U01/U04 reconnection and shutdown only. No F4 or F5 promotion."))
if __name__=="__main__":print(verify())
