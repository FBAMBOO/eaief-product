"""Verify the 024 repair chain, including both failed intermediate installations."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_installed import ROOT,OUT,read,ref,checked,inventory,save
from verify_system_installation_failure import verify as rejected

FOLDER=OUT.parent/"release-024"

def verify():
    record=ref(FOLDER/"result.json");result=read(checked(record))
    predecessor=ref(OUT/"installed-reference-021.json")
    parent=read(checked(predecessor))["candidate"]
    evidence=[predecessor,record]
    intermediate=[]
    prior=parent
    old,sha=inventory(prior);old["inventory.json"]=sha
    for number in ("022","023","024"):
        folder=OUT.parent/("release-"+number)
        impact=ref(folder/"impact.json");actual=read(checked(impact))
        assert actual["parent"]==prior
        cand=actual["candidate"];spec,inv_sha=inventory(cand)
        members=dict(spec,**{"inventory.json":inv_sha})
        assert len(actual["members"])==len(set(old)|set(members))
        assert {s["path"]:(s["before"],s["after"]) for s in actual["members"]}=={key:(old.get(key),members.get(key)) for key in set(old)|set(members)}
        changed=sorted(key for key in set(old)|set(members) if old.get(key)!=members.get(key))
        assert set(actual["changed"])==set(changed)
        build=read(checked(actual["build"]))
        assert build["previous"]==prior["sha256"] and build["candidate_sha256"]==cand["sha256"] and build["files"]==len(spec)
        if number!="024":
            failure=rejected(number)
            detail=read(checked(failure));assert detail["candidate"]==cand and detail["status"]=="REJECTED_INSTALLATION"
            intermediate.append(dict(candidate=cand,prior_candidate=prior,impact=impact,failed_installation=failure,state="REJECTED_INSTALLATION"))
            evidence.extend([failure,*detail["evidence"]])
        else:
            build_parent=prior
        evidence.extend([impact,actual["build"]]);old=members;prior=cand
    assert cand==result["candidate"] and result["parent"]==build_parent
    details={}
    for mode,view in (("registered","U01"),("isolated","U04")):
        complete_pin,= [s for s in result["install"] if Path(s["path"]).parent.name==mode]
        folder=checked(complete_pin).parent
        n={"installation":ref(folder/"installation.json"),"startup_attach_and_exit":ref(folder/"complete.json"),"cleanup":ref(folder/"after-close.json")}
        assert n["startup_attach_and_exit"] in result["install"]
        ins,complete,close=[read(checked(n[k])) for k in ("installation","startup_attach_and_exit","cleanup")]
        assert ins["candidate_sha256"]==cand["sha256"] and ins["inventory_sha256"]==inv_sha and ins["validated_members"]==len(spec)
        assert ins["launcher_sha256"]==spec["ops/open_workspace.py"] and not Path(ins["native_path"]).exists()
        assert complete["clean_install_removed"] and complete["release"]=="024" and complete["mode"]==mode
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
    check=FOLDER/"installation/024/registered/rejected-configuration.json";bad=read(check);assert bad["exit"]!=0 and bad["no_session"];evidence.append(ref(check))
    for folder_name in ("actual-audit-ddl","reviewed-shutdown"):
        folder=FOLDER/folder_name/"run-001"
        execution=ref(folder/"execution.json");x=read(checked(execution));q=x.get("registered",x.get("registration"));reg=read(checked(q))
        assert reg["registered_at"]<=x["started_at"]<=x["ended_at"] and x["candidate"]==reg["candidate"]==cand
        for item in x["raw"]:checked(item)
        evidence.extend([execution,q,*x["raw"]])
        if folder_name=="actual-audit-ddl":
            for mode in ("current","reviewed","archived"):
                raw=read(folder/(mode+".json"));assert raw["mode"]==mode and x["codes"][mode]==0
                historical=mode!="current";suffix="reviewed_transactional_events.sql" if historical else "001_transactional_events.sql"
                assert len(raw["views"])==(8 if mode=="archived" else 9)
                assert {v["purpose"] for v in raw["ddl_reads"]}=={"check_base","prepare_checkpoint"}
                assert all(v["path"].endswith("/"+suffix) for v in raw["ddl_reads"])
                assert raw["database_schemas"] and all(db["columns"]==["tenant","event_id","source_key","body","digest"]+([] if historical else ["payload_expires_at","payload_deleted_at"]) and ("dispose_marker" in db["routines"])== (not historical) for db in raw["database_schemas"])
        else:
            raw=read(folder/"observed.json");assert x["exit"]==0 and raw["service_closed"] and raw["private_root_removed"] and raw["views"]==["U%02d"%i for i in range(1,10)]
    return save("installed-reference-024",dict(revision="CR-F2-005",release=24,baseline=read(ROOT/"baseline-revisions/CR-F2-005/manifest.json")["candidate_sha256"],candidate=cand,parent=parent,build_parent=build_parent,intermediate_builds=intermediate,installation=record,evidence=evidence,recalculator=ref(Path(__file__).resolve()),status="INSTALLED_REFERENCE",details=details,changed_package_members=changed,scope="Normal registered and isolated installations with fresh attachment and shutdown; historical-mode private root removal and live mode-specific database shape. Prior instrumentation and retry observations retained separately. No F4 or F5 adoption."))
if __name__=="__main__":print(verify())
