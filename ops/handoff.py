"""Generate one operator handoff from pinned gate requirements and actual local evidence."""
import hashlib
import json
from contextlib import closing
from pathlib import Path
import runpy
import sqlite3
import sys
import zipfile


ROOT=Path(__file__).resolve().parents[1]


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_handoff(plan):
    if digest(plan)!="2c784f7d3814875267f227a9b45be800ba929217cd01a7ad1a55a1605d09d6c0":
        raise ValueError("Plan digest differs")
    with zipfile.ZipFile(plan) as z:
        def read(rel):
            return json.loads(z.read("EAIEF_development plan/"+rel))
        nodes={r["id"]:r for r in read("dispatch/dag.json")["nodes"]}
        questions=read("gates/human_decisions.json")["decisions"]
    snapshot=json.loads((ROOT/"evidence/dispatch/snapshot.json").read_bytes())
    events=[json.loads(l) for l in (ROOT/"evidence/dispatch/events.jsonl").read_bytes().splitlines()]
    dispatch=runpy.run_path(str(ROOT/"ops/dispatch.py"))
    uri=(ROOT/"evidence/dispatch/journal.sqlite").as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        registered=dispatch["journal_rows"](db)
    if (registered!=events or snapshot["events"]!=len(events)
        or snapshot["local_latest"]!={r["node"]:r["state"] for r in events}):
        raise ValueError("Dispatch projection differs from journal; refresh first")
    dispatch["verify_refs"](registered)
    dest=ROOT/"evidence/admission"
    dest.mkdir(parents=True,exist_ok=True)
    def bound(path):
        return dict(path=path.relative_to(ROOT).as_posix(),sha256=digest(path))
    def link(item,label):
        return "["+label+"](../../"+item["path"]+")"
    packet=dict(status="UNSIGNED",organization_export=None,independent_pin=None,case_id=None,
                registry_candidate_version=None,site_owners=None,site_windows=None,
                requester_statement="User confirmed that only two signature packages were signed and that there were no separate organizations LEDger, site manager or authorization windows.",
                dispatch_basis=snapshot["basis"],dag_sha256=snapshot["dag_sha256"],
                local_work=snapshot["local_latest"],questions=questions,research=[],site_entries=[],stages={})
    text=["# EAIEF Unified manual confirmation form","",
          "This form is submitted to the product owner for response by the organizational custodian, the signatory of the functions and the head of the site.","",
          "# First things first, the record and Core adopt","",
          "1. Please have the product governance lead designate the custodian and independent recalculation party. The custodian shall verify W00-T01, W05-T01, W12-T01, and the original isolated test artifacts, associating them with actual case numbers, candidate versions, validity periods, and withdrawal status. The custodian shall provide exported files from a trusted channel and an independent SHA-256. The sole review basis for the first three tasks is recorded in the execution ledger.",
          "Please review each object as per the table. G2 prioritizes A01, A10, and A02. A07 and A12 require valid readback from A02 before adoption. Each signatory should fill in their position, authorization basis, allowed operations and exclusions, effective time window, and rollback conditions, choosing to approve, return, or reject.",
          "3. The structure, security, procurement and SRE are requested to approve the exact running time, load the artifact and NOTICE, internal use or distribution permits, bulletin disposal, support duration, budget and load. The in-house data of the experiments are archived with the candidates. The business quality boundary values, the on-site SLO and the support commitment are to be given separately by the owner.","",
          "| Batch and Node | Sending to object and original operation | Functions required | Use preset |","|---|---|---|---|"]
    for adr in ("A01","A10","A02","A07","A12","A08","A03","A13","A04","A05","A06","A09","A11","A14"):
        key="X-"+adr
        d=nodes[key]["detail"]
        event=next((e for e in reversed(events) if e["node"]==key),{})
        manifests=[(p,h) for p,h in event.get("evidence",{}).items() if Path(p).name=="subject.json"]
        if len(manifests)>1:
            raise ValueError("Ambiguous candidate in local record: "+key)
        subject=None
        if manifests:
            path,pin=manifests[0]
            subject=bound(ROOT/path)
            if subject["sha256"]!=pin:
                raise ValueError("Candidate differs from recorded subject: "+key)
        row=dict(node=key,local_state=event.get("state"),local_evidence=event.get("evidence",{}),subject=subject,
                 scope_id=d["scope_id"],operation=d["operation"],exclusions=d["out_of_scope"],owner=d["technical_owner"],
                 Q=d["proposed_G_Q"],original_poc=d["applicability"],scope_prerequisites=nodes["S-"+adr]["deps"],
                 independent_review="R-"+adr,organization_decision=None,approved_operations=[],expiry=None,
                 full_ADR_gap=d["full_scope_gap"],reopen=d["reopen"])
        packet["research"].append(row)
        item=link(subject,adr+"Well, that's a good idea, isn't it?") if subject else adr+"Waiting for current candidate Sealed Save"
        text.append(f"| {d['batch']} · S-{adr} | {item} · {d['operation']} | {d['technical_owner']} | {', '.join(row['scope_prerequisites'])} |")
    text+=["","Full SHA-256, restricted range, corresponding Q and PC original assertions, reopening conditions and current technology receipt are in [target-to-subject confirmation data] (requests.json). This machine pair of X-A05 retains a confidence gap between the results and the non-poor business still requires prior approval.","",
           "# The famous field test #","",
           "Each of the following eight items is subject to application for a test window. Each one must be filled in separately from the tenant, source/platform, account-keeping reference, version, adapter, operation, strategic generation, data classification and area, starting and ending time, and approval.","",
           "| Entry point | Environment and permitted operations | Signing post | Conditions to provide |","|---|---|---|---|"]
    for n in nodes.values():
        if n["id"].startswith("ENTRY-I-"):
            d=n["detail"]; packet["site_entries"].append(dict(node=n["id"],**d,site=None,tenant=None,account_ref=None,
                    target_version=None,region=None,window_start=None,window_end=None,authority_record=None))
            text.append(f"| {n['id']} | {d['operation']} | {d['signatories']} | {d['prerequisites']} |")
    text+=["","## F3,F4,F5","",
           "- F3 Controlled slices required for CAP01/02, application of P01-P08, standard self-employed answers, real identity and source. Power is authorized to be limited by SIT and separately confirmed for reception upon completion of the test.",
           "- F4 requires six capabilities, six end-to-end scenarios, 80 functional requirements, 54 system examples, 18 acceptance and inspection standards, 1,008 official matrix receipts and the application of integration qualifications, P14 and defective disposal.",
           "- F5 By local, private, cloud or mixed deployment. F4 and I adapt, specifying site, area, window, SLO, cost, RPO/RTO, duty, return reading and roller.","",
           "The current three phases are pending formal acceptance standards for each of them. The direct prefix to each node and its current status are shown in [complete task ledger] (../dispatch/tasks.tsv).","",
           "# Single Response Fields","",
           "Please complete by item: node and candidate SHA-256, type of application, environment/tenant/site/account safe reference, permitted operation and data range, independent technology receipt, basis for signing a post and authority, decision, restriction, valid window, withdrawal method and original record number. Eight on-site applications and 14 candidates can be answered in turn."]
    for k,n in nodes.items():
        if k in ("F3-SLICE","ENTRY-F3","RUN-F3","F3","F4") or k.startswith(("F5-D-","DEPLOY-D-","ATTEST-D-")):
            packet["stages"][k]=dict(deps=n["deps"],detail=n["detail"],authority=None)
    (dest/"requests.json").write_text(json.dumps(packet,indent=2,ensure_ascii=False),encoding="utf8")
    (dest/"confirmation-form.md").write_text("\n".join(text)+"\n",encoding="utf8")


if __name__=="__main__":
    write_handoff(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT.parent/"EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip")
