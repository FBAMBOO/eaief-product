"""Read back the combined installed build, native launcher exits, scope changes and register answers."""
from collections import Counter
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,OUT,checked,digest,read,ref,save

FOLDER=OUT.parent/"release-016/r2"

def quantity():
    folder=FOLDER/"quantity"
    protocol,opening,execution=[ref(folder/n) for n in ("protocol.json","start.json","result.json")]
    plan,started,end=[read(checked(f)) for f in (protocol,opening,execution)]
    assert end["candidate"]==plan["candidate"] and end["registered"]==started["protocol"]==protocol and end["opening"]==opening
    questions={x["case"]:x for x in read(checked(plan["panel"]))}
    assert ref(folder/"questions.json")["sha256"]==plan["panel"]["sha256"]
    raw,live,oracle=[read(checked(v)) for v in (end["raw"],end["authority"],plan["fixed_gold"])]
    assert raw["start"]==started["at"]<=raw["end"]<=live["at"]<=end["at"]
    keys=set();strata=Counter();arms=("full","reference","lexical")
    for r in raw["records"]:
        c=questions[r["case"]]; req=c["req"];field=plan["fields"][c["family"]]
        key=(r["case"],r["arm"]); assert key not in keys; keys.add(key)
        source,=[i for i in c["snap"]["items"] if i["kind"]=="value" and i["approved"] and i["tenant"]==req["tenant"] and i["scope"]==req["scope"] and i["known"]<=req["as_of"] and i["valid_from"]<=req["as_of"]<i["valid_until"]]
        value=re.fullmatch("The "+re.escape(field)+r" is (\d+) "+re.escape(c["unit"])+" for "+re.escape(req["scope"])+r"\.",source["text"])[1]
        original,=[i for i in r["candidate_inputs"] if i["kind"]=="value" and i["text"]==source["text"] and i["root"]==source["root"]]
        assert c["options"]["ABC".index(oracle[c["case"]])]==int(value)
        actual=r["actual"]; assert (actual["state"],actual["value"],actual["unit"],actual["field"],actual["context"])==("cited",value,c["unit"],field,r["semantic_sha256"])
        assert actual["witnesses"]==[{"source":original["source_ref"],"evidence":original["evidence_ref"]}]
        strata[c["family"]]+=1
    assert keys=={(c,a) for c in questions for a in arms} and len(keys)==144 and set(strata.values())=={24}
    controls=raw["negative"]
    assert {(r["case"],r["arm"]) for r in controls}=={("negative-"+n,a) for n in ("qualified","conflict","missing","wrong_unit","wrong_field") for a in arms}
    assert all(r["actual"]["state"]=="unresolved" and "value" not in r["actual"] for r in controls) and len(controls)==15
    expected={"ordinary":"cited","scoped_field":"unresolved","unsupported":"unresolved","gate_revocation":"denied","grant_revocation":"denied","source_changed":"denied","cross_tenant":"denied","during_read":"denied"}
    assert live["candidate"]==plan["candidate"] and expected.keys()==set(plan["authority_cases"])
    assert {x["check"]:x["result"]["state"] for x in live["checks"]}==expected
    for x in live["checks"]:
        assert x["precondition"]["state"]=="cited" and len(x["precondition"]["witnesses"])==1
        assert x["result"]==x["precondition"] if x["check"]=="ordinary" else "value" not in x["result"]
    assert (raw["model_requests"],live["model_requests"],end["model_requests"])==(0,0,0)
    assert (end["correct"],end["refused"],end["authority_checks"])==(len(keys),len(controls),len(expected))
    criteria={"known_panel":"144/144 registered scalar answers matched their currently scoped statement and 15/15 malformed controls abstained. This panel repeats earlier known synthetic questions.",
              "authorization":"8 native conditions after an observed successful precondition: ordinary read, wrong task field, unsupported field, withdrawn gate/grant, changed source, tenant mismatch, policy withdrawn during read.",
              "scope":"Cited deterministic register only, no inference or full benchmark observation."}
    return save("quantity-016-r2",dict(revision=plan["revision"],candidate_sha256=read(checked(plan["baseline"]))["candidate_sha256"],registration=protocol,
        execution=execution,recalculator=ref(Path(__file__).resolve()),nodes={k:dict(status="PARTIAL",criteria=criteria) for k in ("W06-T03","TRIAL-I-EVALUATION","QUAL-I-EVALUATION","W12-H01")},
        run_binding=dict(candidate=plan["candidate"],dataset=plan["panel"],runner=plan["driver"],raw=[end["raw"],end["authority"],plan["fixed_gold"]],
                         registered_at=started["at"],started_at=raw["start"],ended_at=end["at"],window_sources=[opening,end["raw"],end["authority"],execution],
                         isolation="Isolated production code and local scope authority, synthetic prior register panel.",data_origin="SYNTHETIC")))

def inventory(candidate):
    with ZipFile(checked(candidate)) as zipfile:
        names=zipfile.namelist(); inventory_bytes=zipfile.read("inventory.json"); spec=json.loads(inventory_bytes)
        assert len(names)==len(set(names)) and set(names)==set(spec)|{"inventory.json"}
        assert all(digest(zipfile.read(n))==v for n,v in spec.items())
    return spec,digest(inventory_bytes)

def verify():
    record=ref(FOLDER/"result.json"); result=read(checked(record)); cand=result["candidate"]
    spec,inv_sha=inventory(cand)
    pred={k:inventory(v)[0] for k,v in result["predecessors"].items()}
    changes={k for k in set(pred["reference"])|set(spec) if spec.get(k)!=pred["reference"].get(k)}
    assert changes==set(result["changes_from_013"]) and len(spec)==202 and len(spec)-len(changes)==196
    assert spec["ops/deploy/manager.py"]==pred["operations"]["ops/deploy/manager.py"]
    assert pred["quantity"]["src/eaief/context/quantity.py"]==result["previous_quantity_module_sha256"]
    assert "Workspace component changed: manager.py" in checked(result["first_attempt"]["observed"]).read_text(encoding="utf8")
    qty=quantity(); healthy=ref(OUT/"operations-016-r2-run-001.json")
    from verify_system_operations import verify as reread_ops
    assert reread_ops(FOLDER/"operations/run-001")==healthy
    o=read(checked(healthy));assert o["run_binding"]["candidate"]==cand and o["execution"]==result["operations"] and all(m["capacity_pass"] and m["resource_caps_pass"] for m in o["profiles"].values())
    life=read(checked(result["lifecycle"])); evidence=[result["build"],qty,healthy,result["lifecycle"],result["first_attempt"]["observed"]]
    assert all(spec[k]==pin for k,pin in life["sources"].items() if k in spec)
    for k,v in life["evidence"].items():
        fact=ref(FOLDER/"lifecycle"/k);assert v==fact["sha256"];evidence.append(fact)
    tests=[json.loads(line) for line in (FOLDER/"lifecycle/checks.jsonl").read_bytes().splitlines()]
    assert len(tests)==life["assertions"]==260 and all(t["actual"]==t["expected"] and t["passed"] for t in tests)
    assert {t["profile"] for t in tests}>={"local","private","hybrid","public"}
    details={}
    for mode,view in (("registered","U01"),("isolated","U04")):
        folder=FOLDER/"installation/016-r2"/mode
        n=result["launchers"][mode]; ins,complete,close=[read(checked(n[k])) for k in ("installation","startup_attach_and_exit","cleanup")]
        assert ins["candidate_sha256"]==cand["sha256"] and ins["inventory_sha256"]==inv_sha and ins["validated_members"]==len(spec)
        assert ins["launcher_sha256"]==spec["ops/open_workspace.py"] and not Path(ins["native_path"]).exists()
        assert complete["clean_install_removed"] and complete["release"]=="016-r2" and complete["mode"]==mode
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
    check=FOLDER/"installation/016-r2/registered/rejected-configuration.json";bad=read(check);assert bad["exit"]!=0 and bad["no_session"];evidence.append(ref(check))
    return save("installed-reference",dict(revision="CR-F2-005",baseline=read(checked(result["baseline"]))["candidate_sha256"],candidate=cand,installation=record,
        evidence=evidence,recalculator=ref(Path(__file__).resolve()),status="INSTALLED_REFERENCE",details=details,scope="Default installed candidate for subsequent local tests. Existing results stay bound to their original subject, with F2/F3/F4/F5 and pending conditions assessed separately."))

if __name__=="__main__":
    print(verify())
