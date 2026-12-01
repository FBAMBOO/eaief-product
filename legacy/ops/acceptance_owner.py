"""Prepare case-level acceptance-owner decisions after every signed independent review is present."""
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from check_confirmation import decode
from project_dispatch import DEST, ROOT, frozen, check, sha
from incremental_decisions import fingerprint, read_reference


def target_for(key, node, registry, states, dag):
    detail=node["detail"]
    card=detail["execution_card"]
    keys=[card,*node["deps"]]
    records=registry["records"]
    evidence={k:dict(subject_sha256=records[k]["subject_sha256"], review=records[k]["evidence"]["review"],
                     receipt_digest=states[k]["receipt_digest"]) for k in keys}
    return dict(node_id=key,binding=registry["binding"],dag_sha256=dag,role=node["role"],
                scope="Individual AC acceptances for this internal version",requirement=detail["baseline_acceptance"],
                oracle=detail["independent_oracle"],permit=records["S-SCOPE-"+card]["subject_sha256"],evidence=evidence)


def registered():
    """Read accepted AC receipts from the current case for the offline workbench."""
    if not (DEST/"current.json").is_file():
        return []
    pointer=decode((DEST/"current.json").read_bytes())
    registry=read_reference(DEST,pointer["registry"],r"progress-[a-f0-9]{64}\.json")
    result=[]
    for key,row in sorted(registry["records"].items()):
        if key.startswith("SIGN-AC") and row["status"]=="ACCEPTED":
            receipt=read_reference(DEST,row["evidence"]["subject"],r"additional-work/[a-f0-9]{64}/subject")
            source=receipt["submitted"]
            result.append(dict(node_id=key,scope=receipt["scope"],target_sha256=receipt["target_sha256"],
                               issued_at=row["issued_at"],response=source["path"],response_sha256=source["sha256"]))
    return result


def offers():
    if not (DEST/"current.json").exists():
        return []
    api,nodes,order,dag,_=frozen()
    pointer=decode((DEST/"current.json").read_bytes())
    registry=read_reference(DEST,pointer["registry"],r"progress-[a-f0-9]{64}\.json")
    states=api["evaluate"](nodes,order,registry["records"],registry["binding"],DEST,datetime.now(timezone.utc))
    available=[]
    for key in order:
        if not key.startswith("SIGN-AC") or states[key]["status"]!="READY":
            continue
        node=nodes[key]
        detail=node["detail"]
        card=detail["execution_card"]
        if states[card]["status"]!="ACCEPTED" or any(states[k]["status"]!="ACCEPTED" for k in node["deps"]):
            continue
        target=target_for(key,node,registry,states,dag)
        offer=dict(node_id=key,title=node["title"],target=target,target_sha256=fingerprint(target))
        for file in sorted((ROOT/"evidence"/key).glob("qa-ready-*/qa.json"),reverse=True):
            qa=decode(file.read_bytes())
            if (qa["qa_disposition"]=="TECHNICALLY_READY_FOR_ACCEPTANCE_OWNER" and qa["node_id"]==key
                    and qa["parent_subject"]["sha256"]==target["evidence"][card]["subject_sha256"]
                    and set(qa["subjects"])==set(node["deps"]) and all(
                        qa["subjects"][k]["subject"]["sha256"]==target["evidence"][k]["subject_sha256"] for k in node["deps"])):
                offer["qa"]=dict(scope=qa["scope"],method=qa["method"],limits=qa["scope_limits"],
                                 path=file.relative_to(ROOT).as_posix(),sha256=sha(file.read_bytes()))
                available.append(offer)
                break
    return available


def verify_signoff(key, node, registry, states, dag, item, pool):
    """Bind an owner-attributed response and the independent QA opinion before signoff is enrolled."""
    from decision_bundle import original_form
    subject=decode(pool[item["subject"]])
    target=target_for(key,node,registry,states,dag)
    check(subject["node_id"]==key and subject["target_sha256"]==fingerprint(target),"Accept and accept objects or rely on changed objects")
    def retained(name):
        ref=subject[name]
        raw=pool[ref["path"]]
        check(sha(raw)==ref["sha256"],"Error receiving original summary")
        return raw
    submitted=retained("submitted")
    form=original_form(submitted,"eaief-ac-owner-decisions-v1")
    provenance=decode(retained("provenance"))
    qa=decode(retained("independent_qa"))
    answer=decode(form)
    decisions=[r for r in answer["decisions"] if r["node_id"]==key]
    check(decisions==[dict(node_id=key,target_sha256=fingerprint(target),decision="APPROVE")],"Lack of responsible approval of the exact subject")
    auth=registry["records"]["S-SCOPE-"+node["detail"]["execution_card"]]["evidence"]["authority"]
    authority=read_reference(DEST,auth,r".+")
    check(provenance["authority_id"]==authority["authority_id"] and provenance["role"]==authority["role"] and
          provenance["binding"]==target["binding"] and bool(provenance["source_reference"].strip()) and
          provenance["submitted_sha256"]==sha(submitted) and provenance["response_sha256"]==sha(form),"Recovery from different sources")
    review=decode(pool[item["review"]])
    accepted_at=datetime.fromisoformat(provenance["received_at"].replace("Z","+00:00"))
    exported_at=datetime.fromisoformat(answer["exported_at"].replace("Z","+00:00"))
    reviewed_at=datetime.fromisoformat(review["reviewed_at"].replace("Z","+00:00"))
    assessed_at=datetime.fromisoformat(qa["assessed_at"].replace("Z","+00:00"))
    check(assessed_at.tzinfo is not None and assessed_at<=exported_at,"Individual acceptance decision later than or equal to independent QA opinion")
    check(exported_at<=accepted_at<=reviewed_at<=datetime.now(timezone.utc) and
          review["producer_id"]==provenance["recorded_by"] and
          len({v.strip().casefold() for v in [provenance["authority_id"],review["producer_id"],review["reviewer_id"]]})==3,
          "Inconsistencies between responsible, receiving and independent verification records")
    source_pins=target["evidence"]
    check(qa["node_id"]==key and qa["role"]==node["role"] and qa["qa_disposition"]=="TECHNICALLY_READY_FOR_ACCEPTANCE_OWNER"
          and qa["parent_subject"]["sha256"]==source_pins[node["detail"]["execution_card"]]["subject_sha256"]
          and qa["reviewer_id"]!=provenance["authority_id"] and set(qa["subjects"])==set(node["deps"])
          and all(row["subject"]["sha256"]==source_pins[k]["subject_sha256"] for k,row in qa["subjects"].items()),
          "Independent QA opinion does not cover the current recipient")


def validate(raw):
    data=decode(raw)
    check(data["schema"]=="eaief-ac-owner-decisions-v1" and set(data)=={"schema","exported_at","decisions"},"Individual acceptance decisions are in different formats")
    when=datetime.fromisoformat(data["exported_at"].replace("Z","+00:00"))
    check(when.tzinfo and when<=datetime.now(timezone.utc),"The decision is invalid")
    available={row["node_id"]:row for row in offers()}
    seen=set()
    check(isinstance(data["decisions"],list) and data["decisions"],"lack of item-by-item decision")
    for decision in data["decisions"]:
        key=decision["node_id"]
        check(set(decision)=={"node_id","target_sha256","decision"} and key in available and key not in seen and
              decision["decision"] in ("APPROVE","DEFER","RETURN") and
              decision["target_sha256"]==available[key]["target_sha256"],"Individual acceptance object or pre-receipt changed")
        seen.add(key)
    return data


if __name__=="__main__":
    print(len(validate(Path(sys.argv[1]).read_bytes())["decisions"]))
